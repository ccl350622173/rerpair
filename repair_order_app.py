import io
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
import streamlit as st
from streamlit_drawable_canvas import st_canvas


st.set_page_config(
    page_title="維修單填寫與 LINE 分享系統",
    page_icon="🛠️",
    layout="centered",
)

BASE_DIR = Path(__file__).resolve().parent
FONT_DIR = BASE_DIR / "fonts"
SIGNATURE_DIR = BASE_DIR / "signatures"
PDF_DIR = BASE_DIR / "pdfs"
ORDER_IMAGE_DIR = BASE_DIR / "order_images"

# 符合手機分享圖面寬度、不跳列的雙虛線
MOBILE_DOUBLE_DASH = "- - - - - - - - - - - - - - - - - - -"


def generate_order_ids(now: datetime | None = None) -> tuple[str, str]:
    """
    產生：
    1. 日期：YYYY-MM-DD
    2. 維修單號：日期 + 時間（不含秒），格式 YYYYMMDDHHMM
    """
    current = now or datetime.now()
    date_str = current.strftime("%Y-%m-%d")
    order_no = current.strftime("%Y%m%d%H%M")
    return date_str, order_no


def check_has_drawn_signature(image_data: np.ndarray | None) -> bool:
    """檢查畫布上是否已有手寫筆畫"""
    if image_data is None:
        return False

    arr = np.asarray(image_data)
    if arr.size == 0 or arr.ndim < 2:
        return False

    if arr.ndim == 3 and arr.shape[2] >= 4:
        alpha = arr[:, :, 3]
        if (alpha > 0).any():
            rgb = arr[:, :, :3]
            return bool((rgb < 250).any())
        return False

    if arr.ndim == 3 and arr.shape[2] >= 3:
        return bool((arr[:, :, :3] < 250).any())

    return bool((arr < 250).any())


def _candidate_cjk_fonts() -> list[Path]:
    """依優先順序回傳可能的繁體中文字型路徑"""
    candidates = [
        FONT_DIR / "NotoSansTC-Regular.ttf",
        FONT_DIR / "NotoSansTC-VariableFont_wght.ttf",
        FONT_DIR / "NotoSansCJKtc-Regular.otf",
        FONT_DIR / "cwTeXFangSong.ttf",
        FONT_DIR / "cwTeXKai.ttf",
        Path("C:/Windows/Fonts/msjh.ttc"),
        Path("C:/Windows/Fonts/mingliu.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    if FONT_DIR.exists():
        for ext in ("*.ttf", "*.otf", "*.ttc"):
            for p in sorted(FONT_DIR.glob(ext)):
                if p not in candidates:
                    candidates.insert(0, p)
    return candidates


def _get_pil_font(size: int = 15) -> ImageFont.ImageFont:
    """取得支援中文的 PIL 字型；若無則退回預設字型"""
    for font_path in _candidate_cjk_fonts():
        if not font_path.exists() or font_path.stat().st_size == 0:
            continue
        try:
            return ImageFont.truetype(str(font_path), size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def draw_filename_top_left(img: Image.Image, filename_text: str) -> Image.Image:
    """將 PNG 檔名印在簽名圖面左上方"""
    canvas_img = img.convert("RGBA").copy()
    draw = ImageDraw.Draw(canvas_img, "RGBA")
    font = _get_pil_font(size=15)

    pad_x = 8
    pad_y = 5
    margin_x = 6
    margin_y = 6

    bbox = draw.textbbox((0, 0), filename_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    box_left = margin_x
    box_top = margin_y
    box_right = box_left + text_w + pad_x * 2
    box_bottom = box_top + text_h + pad_y * 2

    draw.rectangle(
        [box_left, box_top, box_right, box_bottom],
        fill=(255, 255, 255, 230),
        outline=(80, 80, 80, 255),
        width=1,
    )
    draw.text(
        (box_left + pad_x, box_top + pad_y - bbox[1]),
        filename_text,
        fill=(20, 20, 20, 255),
        font=font,
    )
    return canvas_img


def save_signature_png(
    image_data: np.ndarray | None,
    order_no: str,
    save_dir: Path = SIGNATURE_DIR,
) -> tuple[bool, str, bytes | None, str]:
    """
    將手寫簽名畫布存成 PNG 檔（左上方印上檔名，供合成 PDF 使用）：
    回傳 (是否成功, 訊息或存檔路徑, PNG bytes, png_filename)
    """
    png_filename = f"簽名_{order_no}.png"

    if not check_has_drawn_signature(image_data):
        return False, "畫布上尚無筆畫，PDF 將保留空白簽名框。", None, png_filename

    arr = np.asarray(image_data)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)

    if arr.ndim == 2:
        img = Image.fromarray(arr, mode="L").convert("RGBA")
    elif arr.shape[2] == 3:
        img = Image.fromarray(arr, mode="RGB").convert("RGBA")
    else:
        img = Image.fromarray(arr[:, :, :4], mode="RGBA")

    stamped_img = draw_filename_top_left(img, png_filename)

    save_dir.mkdir(parents=True, exist_ok=True)
    png_path = save_dir / png_filename
    stamped_img.save(png_path, format="PNG")

    buf = io.BytesIO()
    stamped_img.save(buf, format="PNG")
    return True, str(png_path), buf.getvalue(), png_filename


def _register_pdf_cjk_font() -> tuple[str, Path | None]:
    """
    註冊 ReportLab 繁體中文字型。
    回傳 (font_name, 使用的字型路徑)；若失敗則退回 Helvetica 與 None。
    """
    registered = set(pdfmetrics.getRegisteredFontNames())
    font_name = "RepairOrderCJK"

    for font_path in _candidate_cjk_fonts():
        if not font_path.exists() or font_path.stat().st_size == 0:
            continue
        try:
            if font_name not in registered:
                suffix = font_path.suffix.lower()
                if suffix == ".ttc":
                    pdfmetrics.registerFont(
                        TTFont(font_name, str(font_path), subfontIndex=0)
                    )
                else:
                    pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
                registered.add(font_name)
            return font_name, font_path
        except Exception:
            continue

    return "Helvetica", None


def build_repair_pdf(
    order_data: dict,
    png_bytes: bytes | None = None,
    png_filename: str | None = None,
) -> tuple[bytes, Path | None]:
    """將維修單欄位、施作內容與簽名 PNG 合成為單頁 A4 PDF，並回傳 (PDF bytes, 使用的字型路徑)"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    _, height = A4
    font_name, used_font_path = _register_pdf_cjk_font()

    margin_x = 18 * mm
    y = height - 22 * mm

    c.setFont(font_name, 18)
    c.drawString(margin_x, y, "維 修 單 紀 錄")
    y -= 10 * mm

    c.setFont(font_name, 11)
    lines = [
        f"維修單號：{order_data['order_no']}    開單日期：{order_data['order_date']}",
        f"建檔時間：{order_data['created_at']}",
        f"客戶名稱：{order_data['customer_name']}    統一編號：{order_data['tax_id'] or '無'}",
        f"聯絡電話：{order_data['phone']}",
        f"施作地點：{order_data['location']}",
        f"維修費用：NT$ {order_data['fee']:,}",
    ]
    for line in lines:
        c.drawString(margin_x, y, line)
        y -= 7 * mm

    y -= 3 * mm
    c.drawString(margin_x, y, "施作內容：")
    y -= 6 * mm

    work_desc = order_data.get("work_desc", "")
    text_obj = c.beginText(margin_x, y)
    text_obj.setFont(font_name, 10.5)
    text_obj.setLeading(15)
    chunk_size = 38
    for para in work_desc.splitlines() or [work_desc]:
        if not para:
            text_obj.textLine("")
            continue
        for i in range(0, len(para), chunk_size):
            text_obj.textLine(para[i : i + chunk_size])
    c.drawText(text_obj)

    y = text_obj.getY() - 12 * mm
    c.drawString(margin_x, y, f"客戶簽名：{order_data['signer_name']}")
    y -= 6 * mm

    box_w = 135 * mm
    box_h = 50 * mm
    box_y = max(25 * mm, y - box_h)
    c.rect(margin_x, box_y, box_w, box_h)

    if png_bytes:
        img_reader = ImageReader(io.BytesIO(png_bytes))
        c.drawImage(
            img_reader,
            margin_x + 2 * mm,
            box_y + 2 * mm,
            width=box_w - 4 * mm,
            height=box_h - 4 * mm,
            preserveAspectRatio=True,
            mask="auto",
        )
        if png_filename:
            c.setFont(font_name, 9)
            c.drawString(margin_x, box_y - 5 * mm, f"簽名圖檔：{png_filename}")
    else:
        c.setFont(font_name, 10)
        c.drawString(margin_x + 6 * mm, box_y + box_h / 2, "（空白簽名框）")

    c.showPage()
    c.save()
    return buf.getvalue(), used_font_path


def save_repair_pdf(
    order_data: dict,
    png_bytes: bytes | None = None,
    png_filename: str | None = None,
    save_dir: Path = PDF_DIR,
) -> tuple[str, bytes, Path | None]:
    """儲存維修單 PDF 至本機並回傳 (存檔路徑, PDF bytes, 使用的字型路徑)"""
    pdf_bytes, used_font_path = build_repair_pdf(
        order_data,
        png_bytes=png_bytes,
        png_filename=png_filename,
    )
    save_dir.mkdir(parents=True, exist_ok=True)
    pdf_filename = f"維修單_{order_data['order_no']}.pdf"
    pdf_path = save_dir / pdf_filename
    pdf_path.write_bytes(pdf_bytes)
    return str(pdf_path), pdf_bytes, used_font_path


def render_pdf_to_png(
    pdf_bytes: bytes,
    order_no: str,
    scale: float = 2.0,
    save_dir: Path = ORDER_IMAGE_DIR,
) -> tuple[str, bytes]:
    """將維修單 PDF 第 1 頁渲染為單張 PNG 圖片並存檔"""
    doc = pdfium.PdfDocument(pdf_bytes)
    page = doc[0]
    bitmap = page.render(scale=scale)
    pil_img = bitmap.to_pil().convert("RGB")
    page.close()
    doc.close()

    save_dir.mkdir(parents=True, exist_ok=True)
    img_filename = f"維修單_{order_no}.png"
    img_path = save_dir / img_filename
    pil_img.save(img_path, format="PNG", optimize=True)

    buf = io.BytesIO()
    pil_img.save(buf, format="PNG", optimize=True)
    return str(img_path), buf.getvalue()


def build_line_pdf_share_text(
    order_data: dict,
    pdf_filename: str,
    pdf_saved_path: str,
    public_pdf_url: str,
    share_format: str,
    max_length: int,
) -> str:
    """組合要帶入 LINE 分享視窗的 PDF 檔資訊與 PDF 內容"""
    png_note = f"\n簽名圖檔:{order_data['png_filename']}" if order_data.get("png_filename") else ""
    sig_note = "已手寫簽名" if order_data.get("has_drawn_signature") else "空白簽名框"
    link_line = f"\nPDF 連結:{public_pdf_url.strip()}" if public_pdf_url.strip() else ""

    header = (
        f"{MOBILE_DOUBLE_DASH}\n"
        f"PDF 檔名:{pdf_filename}\n"
        f"本機路徑:{pdf_saved_path}{link_line}\n"
        f"{MOBILE_DOUBLE_DASH}\n"
    )

    if share_format == "完整維修單格式":
        body = (
            f"維修單號:{order_data['order_no']}\n"
            f"開單日期:{order_data['order_date']}\n"
            f"建檔時間:{order_data['created_at']}\n"
            f"{MOBILE_DOUBLE_DASH}\n"
            f"客戶名稱:{order_data['customer_name']}\n"
            f"統一編號:{order_data['tax_id'] or '無'}\n"
            f"聯絡電話:{order_data['phone']}\n"
            f"施作地點:{order_data['location']}\n"
            f"維修費用:NT$ {order_data['fee']:,}\n"
            f"{MOBILE_DOUBLE_DASH}\n"
            f"施作內容:{order_data['work_desc']}\n"
            f"{MOBILE_DOUBLE_DASH}\n"
            f"客戶簽名:{order_data['signer_name']}（{sig_note}）{png_note}\n"
            f"{MOBILE_DOUBLE_DASH}"
        )
    else:
        body = (
            f"維修單 #{order_data['order_no']}（{order_data['order_date']}）\n"
            f"客戶:{order_data['customer_name']}（統編:{order_data['tax_id'] or '無'}）\n"
            f"電話:{order_data['phone']}\n"
            f"地點:{order_data['location']}\n"
            f"費用:NT$ {order_data['fee']:,}\n"
            f"施作內容:{order_data['work_desc']}\n"
            f"簽名:{order_data['signer_name']}（{sig_note}）{png_note}\n"
            f"{MOBILE_DOUBLE_DASH}"
        )

    raw_text = (header + body).strip()
    limit = max(100, int(max_length))
    if len(raw_text) <= limit:
        return raw_text

    suffix = "…（已達字數上限）"
    keep_len = max(1, limit - len(suffix))
    return raw_text[:keep_len].rstrip() + suffix


# --- 初始化 Session 狀態 ---
if "order_generated_at" not in st.session_state:
    st.session_state.order_generated_at = datetime.now()

col_head1, col_head2 = st.columns([3, 1])
with col_head1:
    st.title("🛠️ 維修單填寫系統")
with col_head2:
    st.write("")
    if st.button("🔄 重新產生單號", use_container_width=True):
        st.session_state.order_generated_at = datetime.now()
        st.rerun()

order_date, order_no = generate_order_ids(st.session_state.order_generated_at)
created_at_str = st.session_state.order_generated_at.strftime("%Y-%m-%d %H:%M")

info_c1, info_c2 = st.columns(2)
info_c1.text_input("自動產生日期", value=order_date, disabled=True)
info_c2.text_input("自動產生維修單號（日期+時間，不含秒）", value=order_no, disabled=True)

st.divider()

# --- 表單輸入區 ---
with st.form("repair_order_form"):
    st.subheader("一、客戶與施作資訊")

    col1, col2 = st.columns(2)
    with col1:
        customer_name = st.text_input("客戶名稱 *", placeholder="例如：王大明股份有限公司")
        phone = st.text_input("聯絡人電話 *", placeholder="例如：0912-345-678 或 04-2222-3333")
    with col2:
        tax_id = st.text_input("統一編號", placeholder="8 碼統編（無則留白）", max_chars=8)
        location = st.text_input("施作地點 *", placeholder="例如：台中市西屯區台灣大道三段...")

    fee = st.number_input("費用（NT$）*", min_value=0, step=100, value=0)

    st.subheader("二、施作內容（建議約 100 字）")
    work_desc = st.text_area(
        "施作內容 *",
        height=130,
        max_chars=300,
        placeholder="請簡述故障原因、檢修過程、更換零件與測試結果（建議約 100 字）...",
    )
    st.caption(f"目前字數：{len(work_desc)} 字（建議約 100 字上下）")

    st.subheader("三、客戶簽名")
    signer_name = st.text_input("客戶簽名（姓名）*", placeholder="請輸入簽署人姓名")

    st.write(f"客戶手寫簽名畫布（存檔時將於左上方印上 `簽名_{order_no}.png` 並嵌入 PDF）：")
    sig_col1, sig_col2 = st.columns(2)
    with sig_col1:
        canvas_height = st.slider("畫布高度（px）", min_value=120, max_value=320, value=200, step=20)
    with sig_col2:
        canvas_width_mode = st.selectbox(
            "畫布寬度模式",
            ["適應畫面寬度（640px）", "平板寬幅（760px）", "手機精簡寬度（360px）"],
            index=0,
        )

    width_map = {
        "適應畫面寬度（640px）": 640,
        "平板寬幅（760px）": 760,
        "手機精簡寬度（360px）": 360,
    }
    canvas_width = width_map[canvas_width_mode]
    st.caption("手機或平板上請直接在白色框內以手指或觸控筆滑動簽名。")

    canvas_result = st_canvas(
        fill_color="rgba(255, 255, 255, 0)",
        stroke_width=4,
        stroke_color="#000000",
        background_color="#FFFFFF",
        height=canvas_height,
        width=canvas_width,
        drawing_mode="freedraw",
        return_image_data=True,
        key="customer_signature_canvas",
    )

    image_data = canvas_result.image_data if canvas_result is not None else None
    has_drawn_signature = check_has_drawn_signature(image_data)

    submitted = st.form_submit_button("📄 產生維修單 PDF 與單張 PNG", type="primary", use_container_width=True)

if submitted:
    errors = []
    if not customer_name.strip():
        errors.append("請填寫「客戶名稱」。")
    if tax_id.strip() and (not tax_id.strip().isdigit() or len(tax_id.strip()) != 8):
        errors.append("「統一編號」若有填寫，請輸入 8 位數字。")
    if not phone.strip():
        errors.append("請填寫「聯絡人電話」。")
    if not location.strip():
        errors.append("請填寫「施作地點」。")
    if not work_desc.strip():
        errors.append("請填寫「施作內容」。")
    if not signer_name.strip():
        errors.append("請填寫「客戶簽名」。")

    if errors:
        for err in errors:
            st.error(err)
    else:
        png_ok, png_info, png_bytes, png_fname = save_signature_png(image_data, order_no)
        saved_png_path = png_info if png_ok else None

        order_meta = {
            "order_no": order_no,
            "order_date": order_date,
            "created_at": created_at_str,
            "customer_name": customer_name.strip(),
            "tax_id": tax_id.strip(),
            "phone": phone.strip(),
            "location": location.strip(),
            "work_desc": work_desc.strip(),
            "fee": int(fee),
            "signer_name": signer_name.strip(),
            "has_drawn_signature": has_drawn_signature,
            "png_filename": png_fname if png_ok else "",
        }

        pdf_saved_path, pdf_bytes, used_font_path = save_repair_pdf(
            order_data=order_meta,
            png_bytes=png_bytes if png_ok else None,
            png_filename=png_fname if png_ok else None,
        )
        order_img_path, order_img_bytes = render_pdf_to_png(
            pdf_bytes=pdf_bytes,
            order_no=order_no,
            scale=2.0,
        )

        st.session_state.signature_png_bytes = png_bytes
        st.session_state.signature_png_filename = png_fname
        st.session_state.generated_pdf_bytes = pdf_bytes
        st.session_state.generated_pdf_filename = f"維修單_{order_no}.pdf"
        st.session_state.generated_pdf_path = pdf_saved_path
        st.session_state.pdf_used_font_path = str(used_font_path) if used_font_path else None
        st.session_state.order_img_bytes = order_img_bytes
        st.session_state.order_img_filename = f"維修單_{order_no}.png"
        st.session_state.order_img_path = order_img_path
        st.session_state.order_meta = order_meta

        st.success(f"維修單 `{order_no}` PDF 與單張 PNG 已產生！")
        if used_font_path:
            st.caption(f"PDF 使用字型：`{used_font_path}`")
        else:
            st.warning(
                "找不到可用的繁體中文字型，PDF 將退回 Helvetica，中文可能顯示為方塊。"
                "請將 NotoSansTC-Regular.ttf 放入專案的 fonts/ 資料夾並重新部署。"
            )
        st.info(f"PDF 已存檔：`{pdf_saved_path}`")
        st.info(f"單張維修單 PNG 已存檔：`{order_img_path}`")
        if png_ok:
            st.info(f"簽名圖檔已嵌入 PDF（左上方已印檔名）：`{saved_png_path}`")
        else:
            st.info(png_info)

st.divider()

# --- PDF / 單張 PNG 下載與 LINE 分享區 ---
st.subheader("四、維修單下載（PDF / 單張 PNG）與 LINE 分享")

if "generated_pdf_bytes" in st.session_state and "order_meta" in st.session_state:
    order_meta = st.session_state.order_meta
    pdf_bytes = st.session_state.generated_pdf_bytes
    pdf_filename = st.session_state.generated_pdf_filename
    pdf_saved_path = st.session_state.generated_pdf_path
    order_img_bytes = st.session_state.get("order_img_bytes")
    order_img_filename = st.session_state.get("order_img_filename", f"維修單_{order_meta['order_no']}.png")

    if not st.session_state.get("pdf_used_font_path"):
        st.warning(
            "目前 PDF 未載入繁體中文字型（退回 Helvetica），請將字型檔放入 `fonts/` 後重新產生。"
        )

    dl_col1, dl_col2 = st.columns(2)
    with dl_col1:
        st.download_button(
            label="📄 下載維修單 (.pdf)",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            use_container_width=True,
        )
    with dl_col2:
        if order_img_bytes:
            st.download_button(
                label="🖼️ 下載整張維修單 (.png)",
                data=order_img_bytes,
                file_name=order_img_filename,
                mime="image/png",
                use_container_width=True,
            )

    if order_img_bytes:
        st.image(
            order_img_bytes,
            caption=f"維修單單張 PNG 預覽（存檔後可直接傳到 LINE）：{order_img_filename}",
            use_container_width=True,
        )

    st.markdown("#### LINE 分享視窗設定（帶入 PDF 檔資訊與 PDF 內容）")
    opt_col1, opt_col2 = st.columns(2)
    with opt_col1:
        share_format = st.selectbox(
            "PDF 內容分享格式",
            ["精簡分享版", "完整維修單格式"],
            index=0,
        )
    with opt_col2:
        share_max_len = st.slider(
            "分享文字長度上限（字元）",
            min_value=200,
            max_value=2000,
            value=900,
            step=50,
        )

    public_pdf_url = st.text_input(
        "公開 PDF 下載連結（選填，若有 HTTPS 網址可一併附在 LINE 訊息中）",
        placeholder="例如：https://example.com/pdfs/維修單_202612221026.pdf",
    )

    share_text = build_line_pdf_share_text(
        order_data=order_meta,
        pdf_filename=pdf_filename,
        pdf_saved_path=pdf_saved_path,
        public_pdf_url=public_pdf_url,
        share_format=share_format,
        max_length=share_max_len,
    )
    st.caption(f"目前分享帶入字數：{len(share_text)} / {share_max_len} 字元")
    st.text_area("LINE 分享視窗帶入內容預覽", value=share_text, height=160, disabled=True)

    line_share_url = f"https://line.me/R/msg/text/?{quote(share_text)}"
    st.link_button("開啟LINE分享視窗", url=line_share_url, use_container_width=True)
    st.caption("手機操作建議：先按「下載整張維修單 (.png)」存到相簿或檔案，再於 LINE 聊天室直接選取圖片傳送；若需文字摘要則按「開啟LINE分享視窗」。")
else:
    st.info("請先填寫上方表單並點擊「產生維修單 PDF 與單張 PNG」，即可下載並開啟 LINE 分享視窗。")