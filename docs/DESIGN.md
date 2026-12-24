# my_9videos_youtube 設計書

作成日: 2026-08-05
対象: `unofficial_youtube_9tile_app.py`（Streamlit単一ファイルアプリ）
リポジトリ: https://github.com/noname-404cat/my_9videos_youtube

## 1. 概要と目的

Google Takeout の `watch-history.json`（YouTube視聴履歴）から、
「私を構成するYouTube動画」というテーマで累積視聴回数トップ9を
3×3タイル画像として書き出す Streamlit アプリ。YouTube Data API は
使わず、視聴履歴JSONとサムネイルURL（`i.ytimg.com`）のみで完結する。

X（旧Twitter）投稿用の画像素材を、視聴履歴アップロードだけで
その場で生成できることが目的。

## 2. 機能（3タブ構成）

| タブ | 入力 | 出力 |
|---|---|---|
| 全体 | `watch-history.json`（期間フィルタ任意） | 履歴全体での累積Top9タイル画像（タイトル・チャンネル名付き） |
| チャンネル別 | 同上 + チャンネル選択 | 選択チャンネル内だけでのTop9タイル画像 |
| URL入力 | YouTube URLを改行区切りで入力（履歴アップロード不要） | 入力順で先頭9件、サムネのみのタイル画像 |

- 「全体」「チャンネル別」は視聴回数（累積）降順、同数時は最終視聴日時が新しい方を優先。
- 「URL入力」はランキングせず、入力順・重複除去のみ。
- 生成画像はPNGとしてダウンロード可能。

## 3. アーキテクチャ

単一ファイル（`unofficial_youtube_9tile_app.py`、約950行）に
「データ処理」「画像生成（Pillow）」「Streamlit UI」を同居させた構成。
外部ストレージ・DB・APIキーを一切使わない、クライアントサイド完結型。

```
watch-history.json ─┐
                     ├─ load_watch_history()      … JSONパース・video_id/channel抽出・JST変換
                     ├─ apply_date_filter()        … 期間絞り込み
                     └─ build_top_videos()          … 累積回数集計・Top9抽出
                                │
YouTube URL（手動） ─ build_manual_thumbnail_df()  … video_id抽出・重複除去・先頭N件
                                │
                     ┌──────────┴──────────┐
              generate_tile_image()   generate_thumbnail_only_image()
              （タイトル・チャンネル名あり）  （サムネのみ）
                                │
                         Streamlit UI（st.image / st.download_button）
```

### 主要関数

| 関数 | 役割 |
|---|---|
| `load_watch_history` | JSON→DataFrame。欠落列を補完し、`videoId`/`channel_name`/`time_jst`を導出 |
| `extract_video_id` | `titleUrl`から動画IDを正規表現4パターンで抽出（watch/youtu.be/shorts/live） |
| `build_top_videos` | `video_id`でgroupby、視聴回数と最終視聴日時で降順ソートしTop N |
| `build_manual_thumbnail_df` | URL入力テキストを行分割→ID抽出→重複除去→最大9件 |
| `wrap_text` | 折り返し。1文字ずつ`textlength`で幅判定し、上限行数で省略記号（…）を付与 |
| `generate_tile_image` / `generate_thumbnail_only_image` | Pillowでキャンバスを作り、タイルをグリッド配置して描画 |
| `render_result_block` / `render_thumbnail_only_block` | Streamlit側の共通描画（メトリクス・プレビュー・DLボタン） |

## 4. フォント解決（文字化け対策）

`load_font()` が単純にフォントパス候補を順に試すだけだと、
候補が存在してもCJKグリフを持たない場合（`load_default()`への
フォールバック含む）に日本語が「□」化する問題があった。対策として
**実際に「あ」を描画できるかを検証してから採用する**方式にしている。

```
_find_japanese_font_path()
  → FONT_CANDIDATES を順に試す
      1. リポジトリ同梱（fonts/NotoSansJP-Regular.ttf 等）※現状未同梱
      2. Linux（Streamlit Cloud / Debian の /usr/share/fonts/...）
      3. macOS（ヒラギノ）
      4. Windows（メイリオ・游ゴシック等）
  → 各候補は _supports_japanese() で検証
      「あ」のグリフマスクと未定義文字(U+E000)のグリフマスクを比較し、
      同一（=グリフが無く.notdefにフォールバックしている）なら不採用
  → 全滅時は glob で /usr/share/fonts 以下を総なめ
  → それでも見つからなければ JP_FONT_PATH = None
       → UI上に日本語が□化する旨の警告を表示（st.warning）
```

`load_font(size)` は `lru_cache` でサイズごとにキャッシュ。

**既知の制約**: `fonts/` ディレクトリにフォントファイルを同梱していない
（`requirements.txt`にもフォントパッケージの記載なし）。したがって
Streamlit Community Cloud等、候補パスに日本語フォントが存在しない環境
では `JP_FONT_PATH = None` となり、警告は出るが文字化けは解消しない。
運用環境に応じて以下のいずれかが必要:
- `fonts/NotoSansJP-Regular.ttf` 等をリポジトリに同梱
- `packages.txt` に `fonts-noto-cjk` 等を追加してOS側にインストール

## 5. レイアウト設計

### 5.1 タイル高さの可変化

タイトルの折り返し行数（1〜2行）に応じて、行（3タイル単位）ごとに
必要な高さだけを確保する。旧実装では全タイル一律の固定高さだった
ため、1行で収まるタイトルの下に無駄な余白ができていた（間延び）。

```
text_area_h(n) = TEXT_PAD_TOP + n*TITLE_LINE_H + CHANNEL_GAP + CHANNEL_LINE_H + TEXT_PAD_BOTTOM
                 (n = 1 or 2)
```

`generate_tile_image()` は先に全9件の折り返し結果（`wrap_text`の出力）
を確定させ、行ごとの最大行数からその行の高さを決めてから描画に入る
（同じ行の3タイルは高さを揃える。列ごとの個別最適化はしない）。

### 5.2 主要な座標・サイズ定数

| 定数 | 値 | 意味 |
|---|---|---|
| `IMAGE_W` | 1200 | 画像幅（固定） |
| `GRID_GAP` | 14 | タイル間の間隔（旧22px→詰めて間延び対策） |
| `COLS` / `ROWS` | 3 / 3 | グリッド |
| `THUMB_RATIO` | 16:9 | サムネイル比率 |
| `TITLE_MAX_LINES` | 2 | タイトル折り返し上限行数 |
| `CARD_RADIUS` | 18 | タイル角丸半径 |

画像全体の高さはヘッダー・行ごとの高さ・フッターから動的に算出される
（固定値ではない）。

### 5.3 折り返し・省略のロジック（`wrap_text`)

1文字ずつ `ImageDraw.textlength` で幅を測りながら詰め、上限行数に
達したら残りを打ち切って省略記号「…」を付与する（末尾から1文字ずつ
削って収まる長さを探索）。半角スペース連続などは事前に正規化
（`" ".join(text.split())`）。

## 6. データフロー

```
Google Takeout JSON
  └─ 各エントリ: {title, titleUrl, time, subtitles: [{name, url}]}
       │
       ├─ videoId    ← titleUrl を正規表現で抽出（4パターン対応）
       ├─ title_clean ← title から "を視聴しました" サフィックスを除去
       ├─ channel_name ← subtitles[0].name
       └─ time_jst   ← time(UTC) を Asia/Tokyo に変換
       │
       （video_id または time_jst が欠損した行は dropna で除外）
       │
apply_date_filter（任意）
       │
build_top_videos
  └─ videoId で groupby → watch_count(size), latest_seen_jst(max)
  └─ 同じ videoId の最新行から title/channel_name をメタ情報として merge
  └─ thumbnail_url = https://i.ytimg.com/vi/{videoId}/hqdefault.jpg
  └─ (watch_count desc, latest_seen_jst desc) でソートし上位9件
       │
generate_tile_image → PNG
```

URL入力タブは履歴JSONを経由せず、`build_manual_thumbnail_df` が
テキストエリアの入力行を直接 `video_id` に変換する独立経路。

## 7. 状態管理

- Streamlitのキャッシュデコレータ（`st.cache_data`等）は意図的に不使用。
- URL入力タブの生成結果のみ `st.session_state["manual_df"]` に保持し、
  ボタン押下以外の再実行（他ウィジェット操作によるrerun）で消えない
  ようにしている。
- それ以外（アップロードファイル・日付フィルタ等）はrerunのたびに
  素直に再計算される作り。

## 8. プライバシー / セキュリティ

- YouTube Data API 未使用、APIキー不要。
- アップロードされた `watch-history.json` はメモリ上でのみ処理し、
  サーバー側に保存する実装は無い（Streamlit標準のアップロード機構に依存）。
- サムネイルは `i.ytimg.com` から都度取得するのみで、外部への
  データ送信はサムネイルリクエスト（video_idを含むURL）のみ。

## 9. 既知の課題

- フォント未同梱のため、Streamlit Community Cloud等での日本語表示は
  `packages.txt` 追加かフォント同梱を別途行わないと解決しない（§4参照）。
- タイル画像の角丸に対し、サムネイルは `Image.paste` で矩形貼り付け
  のため、サムネ部分の角は角丸にならない（カード全体としては角丸に
  見えるが、サムネ自体の四隅は直角のまま重なっている）。
- 折り返し・行高さの最適化は「行（3タイル）単位」であり、同じ行の中で
  1タイルだけ2行に折り返すと、その行の他2タイルにも高さが引きずられる
  （列ごとの個別最適化はしていない）。
- サムネイル取得は同期的に1件ずつ`requests.get`しており、9件×通信
  レイテンシがそのまま生成時間に乗る（並列化していない）。
