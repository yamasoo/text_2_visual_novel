# ComfyUI-wallpaper-engine

**繁體中文** | [English](README.en.md) | [日本語](README.ja.md)

把一張完成圖，或「背景＋透明背景立繪」，做成可循環的**動態場景**：視差、光線、霧、泛光、粒子（雨、雪、花瓣、光塵、螢火蟲…）、風，以及人物的呼吸、眨眼、說話。

輸出是單一的 **WebGL2 HTML 檔**（用任何瀏覽器開啟）、可選的 **Wallpaper Engine** 專案，以及可**無縫循環的 MP4／GIF**。

- 一張圖就能做，橫躺、側躺的姿勢也行（頭髮和衣服擺動，身體不動）。
- 眨眼與說話的圖層，是把臉轉正裁切後只重繪眼睛／嘴的區域，再貼回去。
- 場景本身不需要 GPU，在瀏覽器裡就能跑。

## 快速開始

1. 安裝節點包（見[安裝](#安裝)），並**完整重啟 ComfyUI**。
2. 安裝 [ComfyUI-Manga-Screentone](https://github.com/yamasoo/ComfyUI-Manga-Screentone)（範例 workflow 的人物遮罩與深度；模型會自動下載）。
3. 從範本瀏覽器（或 `example_workflows/`）開啟範例 workflow，按**執行**。
4. 打開「HTML 路徑」節點顯示的檔案。按 `H` 隱藏面板、`F` 全螢幕。

## 範例 workflow

每張都有三種語言：沒有後綴＝English、`_zh-TW`＝繁體中文、`_ja`＝日本語。除了文字，內容完全相同。

| 檔名 | 做什麼 |
|---|---|
| `public_sprite_scene_auto` | 生成透明背景全身**立繪**（也存成 RGBA PNG，可直接給視覺小說用）和**背景**，再組合成動態場景。全自動。 |
| `public_whole_image_auto` | 生成**一張圖**（人物＋場景）→ 人物遮罩＋深度 → 動態場景。全自動；人物整層只做輕微呼吸與擺動。 |
| `public_whole_image_manual` | 從**現成的圖**開始，自己塗四個**手動遮罩**（頭髮、眼睛、嘴、衣服；衣服預設靜音）→ 頭髮／衣服擺動、眨眼、說話。 |
| `public_single_scene_faces` | 從**現成的圖**開始：人物遮罩＋深度**全自動**，只要用筆刷塗**眼睛、嘴**（斜的、不規則都可以，不轉正），自動重繪閉眼／張嘴 → 單圖動態場景。 |
| `public_single_scene_faces_auto` | 同上，但**連眼睛、嘴也不用塗**：用臉部偵測節點自動找出位置（大致位置，偏了就改用上一張手塗）。 |
| `public_region_diff` | 圖上塗出任一小塊 → **只重繪那一塊** → 差分圖（整張）＋ RGBA 圖層。表情差分、小物件替換用。 |
| `public_subject_cutout` | 把**主體／武器／對手**切成去背 RGBA，並補好背景。給動作戲「背景不動、主體單獨位移」用。 |

所有額外輸出（MP4、GIF、單張 PNG、Wallpaper Engine 專案）都放在最後一個區段，**預設靜音**，要用時選取節點後按 `Ctrl+M` 解除。預設只輸出 HTML。

### 手動遮罩（`public_whole_image_manual`）

1. 把圖複製到 `ComfyUI/input`，在「完成圖」節點**和**四個遮罩 `LoadImage` 節點都選同一張。
2. 右鍵遮罩節點 → **Open in MaskEditor**，用筆刷塗出該部位，按 **Save**。影像欄要變成 `clipspace/…painted-masked…`。
3. 頭髮和衣服只要大略塗過：「遮罩色彩精修」節點會取塗抹區的主要顏色，在附近找顏色相近的像素（類似魔術棒）。
4. 眨眼需要眼睛遮罩；說話還要嘴遮罩；臉的角度要兩個都有。

## 節點

| 節點 | 功能 |
|---|---|
| 場景設定 | 預設（粒子）、氣氛、風力、光源位置、**版面（直圖完整顯示／填滿）**：直圖預設完整顯示，兩側用圖片自己模糊補滿，不再被裁掉。 |
| 臉部偵測（動漫） | 找出臉，輸出臉、眼、口、臉頰的遮罩（眼口由臉框按比例推算）。需要 `onnxruntime` 與臉框模型（`ComfyUI/models/anime_face/model.onnx`，約 45 MB，可勾 `auto_download`）。圖片標籤（WD14）請另外裝 WD14 標籤節點，本套件不內建。 |
| 場景地圖 | 由背景產生深度／水面／天空地圖（接上深度圖效果才好）。 |
| 場景組裝（整張圖） | 一張圖（人物＋場景）。可接人物遮罩→人物層、擺動遮罩→只有頭髮／衣服擺動、眼／嘴圖層→眨眼／說話。`motion_strength`、`root_fix_percent` 調整擺動感。 |
| 場景組裝（背景＋角色） | 在背景上放一個分開的透明立繪。 |
| 區域裁切 | 取任意形狀遮罩的外接正方形（放大 2.6 倍保留周圍）給模型重繪；輸出裁切圖、裁切遮罩、還原資訊。不需要轉正。 |
| 區域貼回 | 把重繪結果依遮罩貼回原圖（羽化邊緣）；`only_changes` 只保留真的有變的像素。輸出完整圖＋區域遮罩。 |
| 主體切出 | 依主體／武器／對手遮罩切出 RGBA，並用 OpenCV inpaint 補好背景；武器與主體相接處輸出為轉軸。需要 `opencv-python-headless`。 |
| 場景渲染 | HTML → mp4／webm／gif／webp／apng／frames／still（無縫循環）。需要 `playwright` 與 `ffmpeg`。 |
| 匯出 Wallpaper Engine 專案 | HTML → Wallpaper Engine 網頁桌布資料夾；可選擇直接複製到 `projects\myprojects`。 |
| 擺動遮罩整理 | 合併／內縮／整理擺動遮罩（扣掉皮膚、去小碎塊、輪廓帶）。 |
| 遮罩色彩精修 | 粗略筆刷遮罩 → 依顏色相近得到精確遮罩。 |
| 臉部轉正裁切／臉部貼回 | 把臉轉正（依眼→嘴方向）、在裁切圖上重繪、再貼回去。 |

### 區域重繪與主體切出（`public_single_scene_faces`、`public_region_diff`、`public_subject_cutout`）

1. 把圖複製到 `ComfyUI/input`，所有 `LoadImage` 都選同一張。
2. 遮罩節點右鍵 → **Open in MaskEditor** 塗出位置，按 **Save**。只塗要改的那一小塊（眼睛／嘴本身，不要整張臉）。
3. 嘴張太大時降低 denoise（0.4）或塗小一點。武器、對手遮罩預設靜音，要用時 `Ctrl+M` 解除（連同對應存檔節點）。

## 安裝

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/yamasoo/ComfyUI-wallpaper-engine
pip install -r ComfyUI-wallpaper-engine/requirements.txt
# 遮罩／臉部節點另外需要 opencv（已經有 opencv-python 就不用）：
pip install opencv-python-headless
```

完整重啟 ComfyUI（重新執行 workflow 不會重新載入 Python 模組）。

要輸出 MP4／GIF／PNG：`pip install playwright`（並 `playwright install chromium`），另外 `ffmpeg` 要在 PATH 裡。

範例 workflow 用到的模型：Anima 檢查點、`qwen_3_06b_base` 文字編碼器（type `lumina2`）、`qwen_image_vae`；立繪那張還需要 Anima **RGBA** 的 LoRA＋VAE。請在載入器節點選你自己的檔案。

## Wallpaper Engine

「匯出 Wallpaper Engine 專案」節點會寫出含 `index.html`、`project.json`、`preview.jpg` 的資料夾。設定（預設、氣氛、風力、粒子量、視差、泛光、光線、霧、自動鏡頭）會出現在 Wallpaper Engine 右側面板。

- **不要把檔案拖進「建立桌布」。** WE 會把它們當成素材，產生一份沒有設定面板的新專案。
- 把**整個資料夾**複製到 `Wallpaper Engine\projects\myprojects\`（Steam 預設：`C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine\projects\myprojects\`），再到「已安裝」重新整理；或把這個路徑填到節點的 `projects_dir`，節點會幫你複製。
- 也可以用「開啟桌布 → 從檔案開啟桌布」選 `project.json`。

## 疑難排解

- **新節點或新輸入沒出現** — 完整重啟 ComfyUI。
- **「所選的遮罩是空的」** — `LoadImage` 還停在 `example.png`，或沒有在 MaskEditor 按 *Save*。
- **網頁裡的眨眼／說話是灰的** — 眼／嘴圖層沒接，或它們的節點被靜音。
- **頭髮不動／動太多** — 調高或調低 `motion_strength`；`root_fix_percent` 讓靠近身體的頭髮不動。
- **嘴張太大／反光** — 把嘴的重繪 `denoise` 調低（0.4），或把嘴遮罩塗小一點。

## 單獨使用

`scene_core.py` 不需要 ComfyUI 也能跑：

```bash
python scene_core.py build --bg bg.png --char char.png --out scene.html
```

## 授權

MIT，見 [LICENSE](LICENSE)。範例 workflow 用到的模型（Anima、Manga-Screentone 的遮罩模型等）各有自己的授權。
