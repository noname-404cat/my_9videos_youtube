# app.py
# Streamlit: YouTube watch-history.json / URL入力 から
# 3x3 タイル画像を生成するアプリ
#
# 機能:
# - 全体タブ:
#     視聴履歴全体から累積 Top9 動画を 3x3 表示
# - チャンネル別タブ:
#     指定チャンネル内だけで累積 Top9 動画を 3x3 表示
# - URL入力タブ:
#     YouTube URLを改行区切りで入力し、サムネだけの 3x3 を生成
#
# 修正版ポイント:
# - Streamlit キャッシュは使わない
# - URL入力タブの生成結果は session_state で保持
# - ダウンロード用ファイル名を安全化
# - 日本語フォントを実際に日本語が描けるか検証してから採用（文字化け対策）
# - タイトル行数に応じてタイル高さを可変にし、折り返しバグを修正（間延び対策）
#
# 起動:
#   streamlit run app.py

from __future__ import annotations

import glob
import io
import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont


# =========================
# 基本設定
# =========================
st.set_page_config(
    page_title="YouTube視聴履歴 タイル画像メーカー",
    page_icon="📺",
    layout="wide",
)

TITLE_SUFFIX = " を視聴しました"
THUMB_TIMEOUT = 8

# デフォルトテーマ
DEFAULT_THEME = {
    "bg_color": (248, 248, 248),
    "text_color": (40, 40, 40),
    "subtext_color": (110, 110, 110),
    "card_bg": (255, 255, 255),
    "card_border": (225, 225, 225),
    "text_bg": (255, 255, 255),
    "placeholder_bg": (236, 236, 236),
}

# チャンネル別テーマ例
CHANNEL_THEMES = {
    "HikakinTV": {
        "bg_color": (241, 247, 255),
        "text_color": (28, 45, 72),
        "subtext_color": (88, 110, 145),
        "card_bg": (255, 255, 255),
        "card_border": (205, 223, 245),
        "text_bg": (255, 255, 255),
        "placeholder_bg": (228, 238, 250),
    },
    "Ado": {
        "bg_color": (24, 24, 34),
        "text_color": (242, 242, 248),
        "subtext_color": (176, 176, 196),
        "card_bg": (37, 37, 50),
        "card_border": (66, 66, 88),
        "text_bg": (37, 37, 50),
        "placeholder_bg": (54, 54, 70),
    },
    "SixTONES": {
        "bg_color": (245, 242, 238),
        "text_color": (54, 44, 40),
        "subtext_color": (126, 106, 98),
        "card_bg": (255, 252, 249),
        "card_border": (228, 214, 206),
        "text_bg": (255, 252, 249),
        "placeholder_bg": (239, 231, 225),
    },
}

# =========================
# レイアウト定数
# =========================
IMAGE_W = 1200
OUTER_PAD_X = 36
GRID_GAP = 14  # 元は22。間延びの一因だったので詰めた

COLS = 3
ROWS = 3

# ヘッダー（画像上端からの絶対座標）
HEADER_TITLE_Y = 26
HEADER_SUB_Y = 70
HEADER_RULE_Y = 104
BODY_TOP_Y = 132  # 罫線からタイル上端まで28px
FOOTER_H = 42  # 本文下端〜画像下端（フッター文字含む）

# タイル
TILE_W = (IMAGE_W - OUTER_PAD_X * 2 - GRID_GAP * (COLS - 1)) // COLS
THUMB_RATIO = 16 / 9
THUMB_H = int(TILE_W / THUMB_RATIO)
CARD_RADIUS = 18

# テキスト領域（高さは固定せず、行数から積み上げる）
TEXT_PAD_X = 14
TEXT_PAD_TOP = 10
TEXT_PAD_BOTTOM = 12
TITLE_LINE_H = 24
TITLE_MAX_LINES = 2
CHANNEL_GAP = 4
CHANNEL_LINE_H = 20


def text_area_h(title_line_count: int) -> int:
    """タイトル行数から、そのタイルのテキスト領域の高さを求める"""
    n = max(1, min(title_line_count, TITLE_MAX_LINES))
    return (
        TEXT_PAD_TOP
        + n * TITLE_LINE_H
        + CHANNEL_GAP
        + CHANNEL_LINE_H
        + TEXT_PAD_BOTTOM
    )


# URL入力タブ用（サムネだけ）
THUMB_ONLY_TITLE_Y = 26
THUMB_ONLY_SUB_Y = 66
THUMB_ONLY_RULE_Y = 98
THUMB_ONLY_BODY_TOP_Y = 124
THUMB_ONLY_TILE_H = THUMB_H
THUMB_ONLY_IMAGE_H = (
    THUMB_ONLY_BODY_TOP_Y
    + ROWS * THUMB_ONLY_TILE_H
    + (ROWS - 1) * GRID_GAP
    + FOOTER_H
)


# =========================
# フォント
# =========================
APP_DIR = Path(__file__).resolve().parent

FONT_CANDIDATES: list[Path] = [
    # 1) リポジトリ同梱（最優先。環境に依存しないので確実）
    APP_DIR / "fonts" / "NotoSansJP-Regular.ttf",
    APP_DIR / "fonts" / "ipaexg.ttf",
    # 2) Linux（Streamlit Community Cloud / Debian）
    Path("/usr/share/fonts/truetype/fonts-japanese-gothic.ttf"),
    Path("/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf"),
    Path("/usr/share/fonts/opentype/ipaexfont-gothic/ipaexg.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    # 3) macOS
    Path("/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"),
    Path("/System/Library/Fonts/Hiragino Sans.ttc"),
    # 4) Windows
    Path("C:/Windows/Fonts/YuGothM.ttc"),
    Path("C:/Windows/Fonts/meiryo.ttc"),
    Path("C:/Windows/Fonts/msgothic.ttc"),
]


def _supports_japanese(font) -> bool:
    """「あ」が .notdef(□) に落ちていないかを判定する。

    ほぼ全フォントで未定義の私用領域文字と描画結果を比較し、
    同一なら「あ」も □ にフォールバックしていると判断する。
    """
    try:
        ja = font.getmask("あ")
        missing = font.getmask("\ue000")
        if ja.size != missing.size:
            return True
        return bytes(ja) != bytes(missing)
    except Exception:
        return False


def _find_japanese_font_path() -> Optional[str]:
    for path in FONT_CANDIDATES:
        if not path.exists():
            continue
        try:
            probe = ImageFont.truetype(str(path), size=24)
        except Exception:
            continue
        if _supports_japanese(probe):
            return str(path)

    # 候補が全滅した場合の総なめ
    patterns = [
        str(APP_DIR / "fonts" / "*.tt[fc]"),
        str(APP_DIR / "fonts" / "*.otf"),
        "/usr/share/fonts/**/*Noto*CJK*",
        "/usr/share/fonts/**/*ipa*",
    ]
    for pattern in patterns:
        for found in glob.glob(pattern, recursive=True):
            try:
                probe = ImageFont.truetype(found, size=24)
            except Exception:
                continue
            if _supports_japanese(probe):
                return found
    return None


JP_FONT_PATH = _find_japanese_font_path()


@lru_cache(maxsize=32)
def load_font(size: int):
    if JP_FONT_PATH:
        try:
            return ImageFont.truetype(JP_FONT_PATH, size=size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)  # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


FONT_HEADER = load_font(34)
FONT_SUB = load_font(18)
FONT_TITLE = load_font(18)
FONT_CHANNEL = load_font(15)
FONT_FOOTER = load_font(12)
FONT_PH = load_font(18)
FONT_PH_SMALL = load_font(12)
FONT_URL_HEADER = load_font(30)


# =========================
# ユーティリティ
# =========================
def safe_filename(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", text).strip()


# =========================
# データ処理
# =========================
def extract_video_id(url: Optional[str]) -> Optional[str]:
    if not url or not isinstance(url, str):
        return None

    patterns = [
        r"[?&]v=([A-Za-z0-9_-]{11})",
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"/shorts/([A-Za-z0-9_-]{11})",
        r"/live/([A-Za-z0-9_-]{11})",
    ]
    for pattern in patterns:
        m = re.search(pattern, url)
        if m:
            return m.group(1)
    return None


def extract_channel_name(subtitles) -> Optional[str]:
    if isinstance(subtitles, list) and len(subtitles) > 0 and isinstance(subtitles[0], dict):
        return subtitles[0].get("name")
    return None


def clean_title(title: Optional[str]) -> str:
    if not title:
        return "タイトル不明"
    return str(title).replace(TITLE_SUFFIX, "").strip()


def load_watch_history(uploaded_file) -> pd.DataFrame:
    raw = json.load(uploaded_file)
    df = pd.DataFrame(raw)

    if df.empty:
        return df

    if "titleUrl" not in df.columns:
        df["titleUrl"] = None
    if "title" not in df.columns:
        df["title"] = None
    if "time" not in df.columns:
        df["time"] = None
    if "subtitles" not in df.columns:
        df["subtitles"] = None

    df["video_id"] = df["titleUrl"].apply(extract_video_id)
    df["title_clean"] = df["title"].apply(clean_title)
    df["channel_name"] = df["subtitles"].apply(extract_channel_name)
    df["time_utc"] = pd.to_datetime(df["time"], utc=True, errors="coerce")
    df["time_jst"] = df["time_utc"].dt.tz_convert("Asia/Tokyo")

    df = df.dropna(subset=["video_id", "time_jst"]).copy()
    return df


def apply_date_filter(df: pd.DataFrame, start_date: date, end_date: date) -> pd.DataFrame:
    dates = df["time_jst"].dt.date
    return df[(dates >= start_date) & (dates <= end_date)].copy()


def build_top_videos(df: pd.DataFrame, top_n: int = 9) -> pd.DataFrame:
    """
    「自分を構成している動画」なので累積回数ベース。
    同率時は latest_seen_jst が新しい方を上位。
    """
    if df.empty:
        return pd.DataFrame(columns=[
            "video_id", "watch_count", "latest_seen_jst",
            "title", "channel_name", "thumbnail_url"
        ])

    agg = (
        df.groupby("video_id")
        .agg(
            watch_count=("video_id", "size"),
            latest_seen_jst=("time_jst", "max"),
        )
        .reset_index()
    )

    latest_meta_idx = df.groupby("video_id")["time_jst"].idxmax()
    meta = df.loc[latest_meta_idx, ["video_id", "title_clean", "channel_name"]].copy()
    meta = meta.rename(columns={"title_clean": "title"})

    out = agg.merge(meta, on="video_id", how="left")
    out["channel_name"] = out["channel_name"].fillna("チャンネル不明")
    out["thumbnail_url"] = out["video_id"].apply(
        lambda vid: f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    )

    out = out.sort_values(
        ["watch_count", "latest_seen_jst"],
        ascending=[False, False]
    ).reset_index(drop=True)

    return out.head(top_n).copy()


def build_manual_thumbnail_df(text: str, max_n: int = 9) -> pd.DataFrame:
    """
    URL入力タブ用。
    改行区切りのYouTube URLから video_id を抽出し、
    サムネだけ表示するための DataFrame を作る。
    """
    rows = []
    seen = set()

    for line in text.splitlines():
        url = line.strip()
        if not url:
            continue

        video_id = extract_video_id(url)
        if not video_id:
            continue
        if video_id in seen:
            continue

        seen.add(video_id)
        rows.append({
            "video_id": video_id,
            "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        })

        if len(rows) >= max_n:
            break

    return pd.DataFrame(rows)


# =========================
# テーマ
# =========================
def resolve_theme(mode: str, selected_channel: Optional[str] = None) -> dict:
    if mode == "デフォルト":
        return DEFAULT_THEME

    if mode == "自動":
        if selected_channel:
            return CHANNEL_THEMES.get(selected_channel, DEFAULT_THEME)
        return DEFAULT_THEME

    return DEFAULT_THEME


# =========================
# サムネイル取得
# =========================
def fetch_thumbnail(url: str) -> Optional[Image.Image]:
    try:
        resp = requests.get(url, timeout=THUMB_TIMEOUT)
        resp.raise_for_status()
        img = Image.open(io.BytesIO(resp.content)).convert("RGB")
        return img
    except Exception:
        return None


def fit_and_crop(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_w, src_h = img.size
    src_ratio = src_w / src_h
    dst_ratio = target_w / target_h

    if src_ratio > dst_ratio:
        new_h = target_h
        new_w = int(new_h * src_ratio)
    else:
        new_w = target_w
        new_h = int(new_w / src_ratio)

    img = img.resize((new_w, new_h), Image.LANCZOS)

    left = max((new_w - target_w) // 2, 0)
    top = max((new_h - target_h) // 2, 0)

    return img.crop((left, top, left + target_w, top + target_h))


def make_placeholder_thumb(video_id: str, width: int, height: int, theme: dict) -> Image.Image:
    img = Image.new("RGB", (width, height), theme["placeholder_bg"])
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width - 1, height - 1), outline=theme["card_border"], width=1)
    draw.text((20, height // 2 - 22), "No Thumbnail", fill=theme["subtext_color"], font=FONT_PH)
    draw.text((20, height // 2 + 10), video_id, fill=theme["subtext_color"], font=FONT_PH_SMALL)
    return img


# =========================
# テキスト描画
# =========================
def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return draw.textlength(text, font=font)


def _ellipsize(draw: ImageDraw.ImageDraw, line: str, font, max_width: int) -> str:
    if _text_width(draw, line + "…", font) <= max_width:
        return line + "…"
    while line:
        line = line[:-1]
        if _text_width(draw, line + "…", font) <= max_width:
            return line + "…"
    return "…"


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    max_lines: int,
) -> list[str]:
    text = " ".join(str(text).split())
    lines: list[str] = []
    current = ""
    truncated = False

    for ch in text:
        trial = current + ch
        if _text_width(draw, trial, font) <= max_width:
            current = trial
            continue

        if not current:  # 1文字でも入らない場合は諦めて置く
            current = ch
            continue

        lines.append(current)
        current = ch

        if len(lines) >= max_lines:
            truncated = True
            current = ""
            break

    if current:
        lines.append(current)

    if truncated and lines:
        lines[-1] = _ellipsize(draw, lines[-1], font, max_width)

    return lines or [""]


# =========================
# 履歴ベース画像生成
# =========================
def draw_tile(
    base_img: Image.Image,
    row: pd.Series,
    x: int,
    y: int,
    tile_h: int,
    title_lines: list[str],
    title_slot_lines: int,
    theme: dict,
):
    draw = ImageDraw.Draw(base_img)

    draw.rounded_rectangle(
        (x, y, x + TILE_W, y + tile_h),
        radius=CARD_RADIUS,
        fill=theme["card_bg"],
    )

    thumb = fetch_thumbnail(row["thumbnail_url"])
    if thumb is None:
        thumb = make_placeholder_thumb(row["video_id"], TILE_W, THUMB_H, theme)
    else:
        thumb = fit_and_crop(thumb, TILE_W, THUMB_H)

    base_img.paste(thumb, (x, y))

    text_y = y + THUMB_H
    draw.rounded_rectangle(
        (x, text_y, x + TILE_W, y + tile_h),
        radius=CARD_RADIUS,
        fill=theme["text_bg"],
    )
    draw.rectangle((x, text_y, x + TILE_W, text_y + CARD_RADIUS), fill=theme["text_bg"])

    current_y = text_y + TEXT_PAD_TOP
    for line in title_lines:
        draw.text((x + TEXT_PAD_X, current_y), line, fill=theme["text_color"], font=FONT_TITLE)
        current_y += TITLE_LINE_H

    # 同じ行のタイル同士でチャンネル名の高さを揃える
    channel_y = text_y + TEXT_PAD_TOP + title_slot_lines * TITLE_LINE_H + CHANNEL_GAP
    channel_line = wrap_text(
        draw, f"by {row['channel_name']}", FONT_CHANNEL,
        TILE_W - TEXT_PAD_X * 2, max_lines=1,
    )[0]
    draw.text((x + TEXT_PAD_X, channel_y), channel_line, fill=theme["subtext_color"], font=FONT_CHANNEL)

    # 枠線はテキスト背景で消されないよう最後に描く
    draw.rounded_rectangle(
        (x, y, x + TILE_W, y + tile_h),
        radius=CARD_RADIUS,
        outline=theme["card_border"],
        width=1,
    )


def generate_tile_image(top_df: pd.DataFrame, image_title: str, subtitle: str, theme: dict) -> Image.Image:
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title_max_w = TILE_W - TEXT_PAD_X * 2

    # 1) 先に全タイルの折り返しを確定させる
    wrapped = [
        wrap_text(probe, str(r["title"]), FONT_TITLE, title_max_w, TITLE_MAX_LINES)
        for _, r in top_df.iterrows()
    ]

    # 2) 行ごとに必要なぶんだけ高さを確保する（間延びの解消）
    slot_lines: list[int] = []
    row_heights: list[int] = []
    for r in range(ROWS):
        cells = wrapped[r * COLS:(r + 1) * COLS]
        n = max((len(c) for c in cells), default=1)
        slot_lines.append(n)
        row_heights.append(THUMB_H + text_area_h(n))

    body_h = sum(row_heights) + GRID_GAP * (ROWS - 1)
    image_h = BODY_TOP_Y + body_h + FOOTER_H

    img = Image.new("RGB", (IMAGE_W, image_h), theme["bg_color"])
    draw = ImageDraw.Draw(img)

    draw.text((OUTER_PAD_X, HEADER_TITLE_Y), image_title, fill=theme["text_color"], font=FONT_HEADER)
    draw.text((OUTER_PAD_X, HEADER_SUB_Y), subtitle, fill=theme["subtext_color"], font=FONT_SUB)
    draw.line(
        (OUTER_PAD_X, HEADER_RULE_Y, IMAGE_W - OUTER_PAD_X, HEADER_RULE_Y),
        fill=theme["card_border"], width=2,
    )

    y = BODY_TOP_Y
    for r in range(ROWS):
        for c in range(COLS):
            idx = r * COLS + c
            x = OUTER_PAD_X + c * (TILE_W + GRID_GAP)
            if idx < len(top_df):
                draw_tile(
                    img, top_df.iloc[idx], x, y,
                    row_heights[r], wrapped[idx], slot_lines[r], theme,
                )
            else:
                draw.rounded_rectangle(
                    (x, y, x + TILE_W, y + row_heights[r]),
                    radius=CARD_RADIUS,
                    fill=theme["bg_color"],
                    outline=theme["card_border"],
                    width=1,
                )
        y += row_heights[r] + GRID_GAP

    footer = "Generated from Google Takeout watch-history.json / No external YouTube API used"
    draw.text((OUTER_PAD_X, image_h - 26), footer, fill=theme["subtext_color"], font=FONT_FOOTER)

    return img


# =========================
# URL入力用 画像生成（サムネだけ）
# =========================
def draw_thumbnail_only_tile(base_img: Image.Image, row: pd.Series, x: int, y: int, theme: dict):
    draw = ImageDraw.Draw(base_img)

    draw.rounded_rectangle(
        (x, y, x + TILE_W, y + THUMB_ONLY_TILE_H),
        radius=CARD_RADIUS,
        fill=theme["card_bg"],
        outline=theme["card_border"],
        width=1,
    )

    thumb = fetch_thumbnail(row["thumbnail_url"])
    if thumb is None:
        thumb = make_placeholder_thumb(row["video_id"], TILE_W, THUMB_ONLY_TILE_H, theme)
    else:
        thumb = fit_and_crop(thumb, TILE_W, THUMB_ONLY_TILE_H)

    base_img.paste(thumb, (x, y))


def generate_thumbnail_only_image(thumbnail_df: pd.DataFrame, image_title: str, subtitle: str, theme: dict) -> Image.Image:
    img = Image.new("RGB", (IMAGE_W, THUMB_ONLY_IMAGE_H), theme["bg_color"])
    draw = ImageDraw.Draw(img)

    draw.text((OUTER_PAD_X, THUMB_ONLY_TITLE_Y), image_title, fill=theme["text_color"], font=FONT_URL_HEADER)
    draw.text((OUTER_PAD_X, THUMB_ONLY_SUB_Y), subtitle, fill=theme["subtext_color"], font=FONT_SUB)
    draw.line(
        (OUTER_PAD_X, THUMB_ONLY_RULE_Y, IMAGE_W - OUTER_PAD_X, THUMB_ONLY_RULE_Y),
        fill=theme["card_border"], width=2,
    )

    start_y = THUMB_ONLY_BODY_TOP_Y
    for idx, (_, row) in enumerate(thumbnail_df.iterrows()):
        r = idx // COLS
        c = idx % COLS
        x = OUTER_PAD_X + c * (TILE_W + GRID_GAP)
        y = start_y + r * (THUMB_ONLY_TILE_H + GRID_GAP)
        draw_thumbnail_only_tile(img, row, x, y, theme)

    total_slots = ROWS * COLS
    for idx in range(len(thumbnail_df), total_slots):
        r = idx // COLS
        c = idx % COLS
        x = OUTER_PAD_X + c * (TILE_W + GRID_GAP)
        y = start_y + r * (THUMB_ONLY_TILE_H + GRID_GAP)

        draw.rounded_rectangle(
            (x, y, x + TILE_W, y + THUMB_ONLY_TILE_H),
            radius=CARD_RADIUS,
            fill=theme["bg_color"],
            outline=theme["card_border"],
            width=1,
        )

    footer = "Generated from manually entered YouTube URLs / Thumbnail-only mode"
    draw.text((OUTER_PAD_X, THUMB_ONLY_IMAGE_H - 24), footer, fill=theme["subtext_color"], font=FONT_FOOTER)

    return img


def pil_image_to_png_bytes(img: Image.Image) -> bytes:
    bio = io.BytesIO()
    img.save(bio, format="PNG")
    return bio.getvalue()


# =========================
# 共通描画
# =========================
def render_result_block(
    df_source: pd.DataFrame,
    image_title: str,
    subtitle: str,
    theme: dict,
    download_filename: str,
    empty_message: str,
):
    if df_source.empty:
        st.warning(empty_message)
        return

    top_df = build_top_videos(df_source, top_n=9)

    with st.spinner("画像生成中..."):
        summary_image = generate_tile_image(
            top_df=top_df,
            image_title=image_title,
            subtitle=subtitle,
            theme=theme,
        )
        png_bytes = pil_image_to_png_bytes(summary_image)

    col1, col2, col3 = st.columns(3)
    col1.metric("総視聴履歴数", f"{len(df_source):,}")
    col2.metric("ユニーク動画数", f"{df_source['video_id'].nunique():,}")
    col3.metric("画像タイル数", f"{len(top_df):,}/9")

    st.markdown("---")
    st.subheader("生成画像プレビュー")
    st.image(summary_image, use_container_width=True)

    st.download_button(
        label="PNGをダウンロード",
        data=png_bytes,
        file_name=download_filename,
        mime="image/png",
        use_container_width=True,
    )

    st.markdown("---")
    st.subheader("選ばれた9本")

    preview_cols = st.columns(3)
    for idx, row in enumerate(top_df.itertuples(index=False)):
        with preview_cols[idx % 3]:
            st.image(row.thumbnail_url, use_container_width=True)
            st.markdown(f"**{row.title}**")
            st.caption(f"{row.channel_name}")


def render_thumbnail_only_block(
    thumbnail_df: pd.DataFrame,
    image_title: str,
    subtitle: str,
    theme: dict,
    download_filename: str,
):
    if thumbnail_df.empty:
        st.warning("有効なYouTube URLが見つかりませんでした。")
        return

    with st.spinner("画像生成中..."):
        summary_image = generate_thumbnail_only_image(
            thumbnail_df=thumbnail_df,
            image_title=image_title,
            subtitle=subtitle,
            theme=theme,
        )
        png_bytes = pil_image_to_png_bytes(summary_image)

    col1, col2 = st.columns(2)
    col1.metric("採用件数", f"{len(thumbnail_df):,}/9")
    col2.metric("表示形式", "サムネのみ")

    st.markdown("---")
    st.subheader("生成画像プレビュー")
    st.image(summary_image, use_container_width=True)

    st.download_button(
        label="PNGをダウンロード",
        data=png_bytes,
        file_name=download_filename,
        mime="image/png",
        use_container_width=True,
    )

    st.markdown("---")
    st.subheader("採用された動画ID")
    st.dataframe(thumbnail_df[["video_id"]], use_container_width=True, hide_index=True)


# =========================
# UI
# =========================
if "manual_df" not in st.session_state:
    st.session_state["manual_df"] = None

st.title("📺 YouTube視聴履歴 タイル画像メーカー")
st.caption("watch-history.json から累積 Top9 を作る方法と、YouTube URL を直接入力してサムネだけの 3×3 を作る方法に対応しています。")

if JP_FONT_PATH is None:
    st.warning(
        "日本語フォントが見つかりませんでした。生成画像の日本語が □ になります。"
        "リポジトリの fonts/ に NotoSansJP-Regular.ttf を置くか、"
        "packages.txt に fonts-ipafont-gothic を追加してください。"
    )

with st.sidebar:
    st.header("設定")
    uploaded_file = st.file_uploader(
        "watch-history.json をアップロード",
        type=["json"],
        accept_multiple_files=False,
    )

    date_filter_enabled = st.checkbox("期間で絞り込む", value=False)
    theme_mode = st.selectbox("背景テーマ", ["デフォルト", "自動"])

# 履歴データがなくても URL入力タブは使えるようにする
df = None
df_filtered = None
all_channels = []
start_date = None
end_date = None

if uploaded_file is not None:
    try:
        df = load_watch_history(uploaded_file)
    except Exception as e:
        st.error(f"JSONの読み込みに失敗しました: {e}")
        st.stop()

    if not df.empty:
        min_date = df["time_jst"].dt.date.min()
        max_date = df["time_jst"].dt.date.max()

        with st.sidebar:
            if date_filter_enabled:
                start_date = st.date_input("開始日", value=min_date, min_value=min_date, max_value=max_date)
                end_date = st.date_input("終了日", value=max_date, min_value=min_date, max_value=max_date)
                if start_date > end_date:
                    st.error("開始日は終了日以前にしてください。")
                    st.stop()
            else:
                start_date = min_date
                end_date = max_date

        df_filtered = apply_date_filter(df, start_date, end_date)
        if not df_filtered.empty:
            all_channels = sorted(df_filtered["channel_name"].dropna().unique().tolist())

tab_all, tab_channel, tab_url = st.tabs(["全体", "チャンネル別", "URL入力"])

with tab_all:
    if uploaded_file is None:
        st.info("このタブを使うには watch-history.json をアップロードしてください。")
    elif df is None or df.empty:
        st.warning("動画として扱える履歴が見つかりませんでした。")
    elif df_filtered is None or df_filtered.empty:
        st.warning("指定期間にデータがありません。")
    else:
        theme_all = resolve_theme("デフォルト", None)
        title_all = "#私を構成するYouTube動画"
        subtitle_all = f"対象期間：{start_date} ～ {end_date}"
        render_result_block(
            df_source=df_filtered,
            image_title=title_all,
            subtitle=subtitle_all,
            theme=theme_all,
            download_filename="my_core_videos_tile_all.png",
            empty_message="表示できる動画がありません。",
        )

with tab_channel:
    if uploaded_file is None:
        st.info("このタブを使うには watch-history.json をアップロードしてください。")
    elif df is None or df.empty:
        st.warning("動画として扱える履歴が見つかりませんでした。")
    elif df_filtered is None or df_filtered.empty:
        st.warning("指定期間にデータがありません。")
    elif not all_channels:
        st.warning("チャンネル情報がある履歴が見つかりませんでした。")
    else:
        st.subheader("チャンネルを選択")
        selected_channel = st.selectbox(
            "対象チャンネル",
            options=all_channels,
            index=0,
            key="selected_channel_tab",
        )

        df_channel = df_filtered[df_filtered["channel_name"] == selected_channel].copy()
        theme_channel = resolve_theme(theme_mode, selected_channel)
        title_channel = f"#私を構成するYouTube動画（チャンネル：{selected_channel}）"
        subtitle_channel = f"対象期間：{start_date} ～ {end_date}"
        channel_filename = safe_filename(selected_channel)

        render_result_block(
            df_source=df_channel,
            image_title=title_channel,
            subtitle=subtitle_channel,
            theme=theme_channel,
            download_filename=f"my_core_videos_tile_{channel_filename}.png",
            empty_message="このチャンネルでは表示できる動画がありません。",
        )

with tab_url:
    st.subheader("YouTube URLからサムネだけの3×3を作る")
    st.caption("視聴履歴アップロードなしでも使えます。YouTube URL を1行ずつ入力してください。先頭から最大9件を採用し、重複URLは除外します。")

    url_text = st.text_area(
        "YouTube URL を改行区切りで入力",
        height=240,
        placeholder=(
            "https://www.youtube.com/watch?v=xxxxxxxxxxx\n"
            "https://youtu.be/yyyyyyyyyyy\n"
            "https://www.youtube.com/shorts/zzzzzzzzzzz"
        ),
        key="manual_url_input",
    )

    if st.button("URLから画像を生成", use_container_width=True):
        st.session_state["manual_df"] = build_manual_thumbnail_df(url_text, max_n=9)

    manual_df = st.session_state["manual_df"]

    if manual_df is not None:
        manual_theme = DEFAULT_THEME
        manual_title = "#私を構成するYouTube動画（手動選択）"
        subtitle_manual = f"採用件数：{len(manual_df)} / 9"

        render_thumbnail_only_block(
            thumbnail_df=manual_df,
            image_title=manual_title,
            subtitle=subtitle_manual,
            theme=manual_theme,
            download_filename="my_thumbnail_board.png",
        )
    else:
        st.info("URLを入力して「URLから画像を生成」を押すと、サムネだけの3×3画像を作れます。")

with st.expander("このアプリの扱いについて"):
    st.markdown(
        """
- 入力は Google Takeout の `watch-history.json` を想定しています。
- YouTube Data API は使っていません。
- Streamlit のキャッシュ機能は使っていません。
- アップロードファイルはこの実行中のメモリ上で処理し、アプリ側で保存する実装にはしていません。
- サムネイルは `i.ytimg.com` からベストエフォート取得しており、取得できない場合は代替表示になります。
- チャンネル別タブでは、選択したチャンネル内だけで動画 Top9 を作成します。
- URL入力タブでは、URLから取得できるサムネイルのみを使って画像を生成します。
        """
    )
