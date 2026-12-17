import base64
import io
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import streamlit as st
import streamlit.components.v1 as components
from streamlit_drawable_canvas import st_canvas


st.set_page_config(
    page_title="維修單填寫與分享系統",
    page_icon="🛠️",
    layout="centered",
)

BASE_DIR = Path(__file__).resolve().parent
SIGNATURE_DIR = BASE_DIR / "signatures"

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


def _get_font(size: int = 15) -> ImageFont.ImageFont:
    """取得支援中文的字型；若無系統中文字型則退回預設字型"""
    font_candidates = [
        "C:/Windows/Fonts/msjh.ttc",
        "C:/Windows/Fonts/mingliu.ttc",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in font_candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def draw_filename_top_left(img: Image.Image, filename_text: str) -> Image.Image:
    """將 PNG 檔名印在簽名圖面左上方"""
    canvas_img = img.convert("RGBA").copy()
    draw = ImageDraw.Draw(canvas_img, "RGBA")
    font = _get_font(size=15)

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
    將手寫簽名畫布存成 PNG 檔（左上方印上檔名）：
    回傳 (是否成功, 訊息或存檔路徑, PNG bytes, png_filename)
    """
    png_filename = f"簽名_{order_no}.png"

    if not check_has_drawn_signature(image_data):
        return False, "畫布上尚無筆畫，未產生 PNG 簽名檔。", None, png_filename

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


def build_repair_txt(
    order_no: str,
    order_date: str,
    created_at: str,
    customer_name: str,
    tax_id: str,
    phone: str,
    location: str,
    work_desc: str,
    fee: int,
    signer_name: str,
    has_drawn_signature: bool,
    png_saved_path: str | None,
    blank_signature_box: bool,
) -> str:
    """組合維修單文字檔內容（雙虛線符合手機分享寬度、不跳列）"""
    sig_status = "已於手寫畫布簽名" if has_drawn_signature else "未於畫布繪製筆畫"
    base_sig = f"{signer_name.strip() or '（未填寫）'}（{sig_status}）"
    signature_line = (
        f"{base_sig} / 簽名欄:[          ]"
        if blank_signature_box
        else base_sig
    )
    png_line = f"簽名圖檔:{Path(png_saved_path).name}\n" if png_saved_path else ""

    content = (
        f"{MOBILE_DOUBLE_DASH}\n"
        f"維修單號:{order_no}\n"
        f"開單日期:{order_date}\n"
        f"建檔時間:{created_at}\n"
        f"{MOBILE_DOUBLE_DASH}\n"
        f"客戶名稱:{customer_name.strip()}\n"
        f"統一編號:{tax_id.strip() or '無'}\n"
        f"聯絡電話:{phone.strip()}\n"
        f"施作地點:{location.strip()}\n"
        f"維修費用:NT$ {fee:,}\n"
        f"{MOBILE_DOUBLE_DASH}\n"
        f"施作內容:{work_desc.strip()}\n"
        f"{MOBILE_DOUBLE_DASH}\n"
        f"客戶簽名:{signature_line}\n"
        f"{png_line}"
        f"{MOBILE_DOUBLE_DASH}\n"
    )
    return content


def build_share_text(
    order_data: dict,
    full_txt: str,
    share_format: str,
    max_length: int,
) -> str:
    """依指定格式與字元長度上限產生分享用文字"""
    if share_format == "完整維修單格式":
        raw_text = full_txt.strip()
    else:
        png_note = f"\n簽名圖檔:{order_data['png_filename']}" if order_data.get("png_filename") else ""
        sig_note = "已手寫簽名" if order_data.get("has_drawn_signature") else "未繪製筆畫"
        raw_text = (
            f"{MOBILE_DOUBLE_DASH}\n"
            f"維修單 #{order_data['order_no']}（{order_data['order_date']}）\n"
            f"客戶:{order_data['customer_name']}（統編:{order_data['tax_id'] or '無'}）\n"
            f"電話:{order_data['phone']}\n"
            f"地點:{order_data['location']}\n"
            f"費用:NT$ {order_data['fee']:,}\n"
            f"施作內容:{order_data['work_desc']}\n"
            f"簽名:{order_data['signer_name']}（{sig_note}）{png_note}\n"
            f"{MOBILE_DOUBLE_DASH}"
        ).strip()

    limit = max(100, int(max_length))
    if len(raw_text) <= limit:
        return raw_text

    suffix = "…（已達字數上限）"
    keep_len = max(1, limit - len(suffix))
    return raw_text[:keep_len].rstrip() + suffix


def render_multi_file_share_button(
    txt_content: str,
    txt_filename: str,
    png_bytes: bytes | None,
    png_filename: str | None,
    share_caption: str,
) -> None:
    """透過瀏覽器 Web Share API 分享維修單文字檔與簽名 PNG 圖檔兩個檔案"""
    txt_b64 = base64.b64encode(txt_content.encode("utf-8-sig")).decode("ascii")
    has_png = bool(png_bytes and png_filename)
    png_b64 = base64.b64encode(png_bytes).decode("ascii") if has_png else ""
    safe_png_name = png_filename or "signature.png"
    safe_caption = share_caption.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")

    html_code = f"""
    <div style="margin: 6px 0;">
      <button id="shareFilesBtn" style="
        width: 100%;
        padding: 10px 14px;
        font-size: 15px;
        font-weight: 600;
        border-radius: 8px;
        border: 1px solid #d0d7de;
        background-color: #ffffff;
        color: #1f2328;
        cursor: pointer;
      ">📤 分享兩個檔案（維修單 .txt + 簽名 .png）</button>
      <div id="shareFileStatus" style="font-size: 12px; color: #57606a; margin-top: 6px;"></div>
    </div>
    <script>
      function b64ToFile(b64, filename, mimeType) {{
        const byteCharacters = atob(b64);
        const byteNumbers = new Array(byteCharacters.length);
        for (let i = 0; i < byteCharacters.length; i++) {{
          byteNumbers[i] = byteCharacters.charCodeAt(i);
        }}
        const byteArray = new Uint8Array(byteNumbers);
        return new File([byteArray], filename, {{ type: mimeType }});
      }}

      document.getElementById("shareFilesBtn").addEventListener("click", async () => {{
        const statusEl = document.getElementById("shareFileStatus");
        try {{
          const files = [
            b64ToFile("{txt_b64}", "{txt_filename}", "text/plain;charset=utf-8")
          ];
          const hasPng = {"true" if has_png else "false"};
          if (hasPng) {{
            files.push(b64ToFile("{png_b64}", "{safe_png_name}", "image/png"));
          }}

          if (navigator.canShare && navigator.canShare({{ files }})) {{
            await navigator.share({{
              title: "維修單與簽名檔",
              text: "{safe_caption}",
              files: files
            }});
            statusEl.textContent = "已開啟系統分享面板，可選擇 LINE / Telegram 傳送檔案。";
          }} else {{
            statusEl.textContent = "此瀏覽器不支援直接多檔分享，請使用上方「下載維修單文字檔 (.txt)」與「下載簽名圖檔 (.png)」後再傳送。";
          }}
        }} catch (err) {{
          if (err && err.name !== "AbortError") {{
            statusEl.textContent = "分享未完成或受瀏覽器限制，請改用上方下載按鈕取得兩個檔案。";
          }}
        }}
      }});
    </script>
    """
    components.html(html_code, height=74)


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

# 自動帶入的日期與單號資訊卡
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

    st.write(f"客戶手寫簽名畫布（存檔時將於左上方印上 `簽名_{order_no}.png`）：")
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
    blank_signature_box = st.checkbox("同時在文字檔中保留空白簽名框框", value=False)

    submitted = st.form_submit_button("📄 產生維修單文字檔與簽名 PNG", type="primary", use_container_width=True)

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
        saved_path = png_info if png_ok else None

        txt_content = build_repair_txt(
            order_no=order_no,
            order_date=order_date,
            created_at=created_at_str,
            customer_name=customer_name,
            tax_id=tax_id,
            phone=phone,
            location=location,
            work_desc=work_desc,
            fee=int(fee),
            signer_name=signer_name,
            has_drawn_signature=has_drawn_signature,
            png_saved_path=saved_path,
            blank_signature_box=blank_signature_box,
        )
        st.session_state.generated_txt = txt_content
        st.session_state.generated_filename = f"維修單_{order_no}.txt"
        st.session_state.signature_png_bytes = png_bytes
        st.session_state.signature_png_filename = png_fname
        st.session_state.signature_png_path = saved_path
        st.session_state.order_meta = {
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

        st.success(f"維修單 `{order_no}` 文字檔已產生！")
        if png_ok:
            st.success(f"簽名 PNG 已存檔（左上方已印上檔名）：`{saved_path}`")
        else:
            st.info(png_info)

st.divider()

# --- 預覽、下載與分享視窗區 ---
st.subheader("四、文字檔預覽、下載與分享視窗")

if "generated_txt" in st.session_state and "order_meta" in st.session_state:
    preview_txt = st.session_state.generated_txt
    filename = st.session_state.generated_filename
    order_meta = st.session_state.order_meta

    st.markdown(
        f"""
        <div style="
            font-family: monospace;
            white-space: nowrap;
            overflow-x: auto;
            background-color: #f6f8fa;
            border: 1px solid #d0d7de;
            border-radius: 6px;
            padding: 12px;
            font-size: 13px;
            line-height: 1.5;
        ">{preview_txt.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br>')}</div>
        """,
        unsafe_allow_html=True,
    )

    dl_col1, dl_col2 = st.columns(2)
    with dl_col1:
        st.download_button(
            label="⬇️ 下載維修單文字檔 (.txt)",
            data=preview_txt.encode("utf-8-sig"),
            file_name=filename,
            mime="text/plain",
            use_container_width=True,
        )
    with dl_col2:
        if st.session_state.get("signature_png_bytes"):
            st.download_button(
                label="🖼️ 下載簽名圖檔 (.png)",
                data=st.session_state.signature_png_bytes,
                file_name=st.session_state.signature_png_filename,
                mime="image/png",
                use_container_width=True,
            )
        else:
            st.button("🖼️ 無簽名 PNG 可下載", disabled=True, use_container_width=True)

    if st.session_state.get("signature_png_bytes"):
        st.image(
            st.session_state.signature_png_bytes,
            caption=f"已存檔簽名圖（左上方已印檔名）：{st.session_state.signature_png_filename}",
            width=320,
        )

    st.markdown("#### 分享連結格式與字數上限設定")
    opt_col1, opt_col2 = st.columns(2)
    with opt_col1:
        share_format = st.selectbox(
            "分享文字格式",
            ["精簡分享版", "完整維修單格式"],
            index=0,
        )
    with opt_col2:
        share_max_len = st.slider(
            "分享文字長度上限（字元）",
            min_value=200,
            max_value=2000,
            value=800,
            step=50,
        )

    share_text = build_share_text(
        order_data=order_meta,
        full_txt=preview_txt,
        share_format=share_format,
        max_length=share_max_len,
    )
    st.caption(f"目前分享帶入字數：{len(share_text)} / {share_max_len} 字元")
    st.text_area("分享連結帶入文字預覽", value=share_text, height=130, disabled=True)

    render_multi_file_share_button(
        txt_content=preview_txt,
        txt_filename=filename,
        png_bytes=st.session_state.get("signature_png_bytes"),
        png_filename=st.session_state.get("signature_png_filename"),
        share_caption=share_text,
    )

    share_col1, share_col2 = st.columns(2)
    with share_col1:
        line_share_url = f"https://line.me/R/msg/text/?{quote(share_text)}"
        st.link_button("開啟LINE分享視窗", url=line_share_url, use_container_width=True)

    with share_col2:
        tg_share_url = f"https://t.me/share/url?url={quote(' ')}&text={quote(share_text)}"
        st.link_button("開啟TELEGRAM分享視窗", url=tg_share_url, use_container_width=True)
else:
    st.info("請先填寫上方表單並點擊「產生維修單文字檔與簽名 PNG」，即可預覽內容並開啟 LINE 或 TELEGRAM 分享視窗。")