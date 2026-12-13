# ComfyUI-wallpaper-engine

[繁體中文](README.md) | [English](README.en.md) | **日本語**

完成した 1 枚の画像、または「背景＋背景透過の立ち絵」を、**ループする動くシーン**にします。視差、光線、霧、ブルーム、パーティクル（雨・雪・花びら・光の粒・蛍…）、風、そしてキャラクターの呼吸・まばたき・おしゃべり。

出力は単一の **WebGL2 HTML ファイル**（どのブラウザでも開けます）、オプションの **Wallpaper Engine** プロジェクト、**シームレスループの MP4／GIF** です。

- 1 枚の画像から作れます。横たわったポーズや横向きでも OK（髪と服が揺れ、体は動きません）。
- まばたきと口パクのレイヤーは、顔を正立させて切り出し、目／口の部分だけを描き直して貼り戻して作ります。
- シーン自体に GPU は不要で、ブラウザ上で動きます。

## クイックスタート

1. ノードパックをインストールし（[インストール](#インストール)参照）、**ComfyUI を完全に再起動**します。
2. [ComfyUI-Manga-Screentone](https://github.com/yamasoo/ComfyUI-Manga-Screentone) をインストールします（サンプルの人物マスクと深度用。モデルは自動ダウンロード）。
3. テンプレートブラウザ（または `example_workflows/`）からサンプルワークフローを開き、**実行**します。
4. 「HTML のパス」ノードに表示されたファイルを開きます。`H` でパネルを隠し、`F` で全画面。

## サンプルワークフロー

どれも 3 言語あります：接尾辞なし＝English、`_zh-TW`＝繁體中文、`_ja`＝日本語。文章以外は同一です。

| ファイル | 内容 |
|---|---|
| `public_sprite_scene_auto` | 背景透過の全身**立ち絵**（RGBA PNG としても保存。そのままビジュアルノベルに使えます）と**背景**を生成し、動くシーンに合成します。全自動。 |
| `public_whole_image_auto` | **1 枚の絵**（キャラ＋背景）を生成 → 人物マスク＋深度 → 動くシーン。全自動。キャラクターレイヤーはわずかに呼吸・揺れるだけです。 |
| `public_whole_image_manual` | **既存の画像**から始め、**手塗りの 4 つのマスク**（髪・目・口・服。服は既定でミュート）→ 髪／服の揺れ、まばたき、口パク。 |
| `public_single_scene_faces` | **既存の画像**から開始：人物マスク＋深度は**自動**、**目と口**だけブラシで塗れば（斜め・不規則 OK、回転なし）閉じ目・開口を描き直し → 単一画像の動くシーン。 |
| `public_single_scene_faces_auto` | 同上ですが、**目と口も塗らなくてよい**：顔検出ノードが位置を自動で見つけます（おおよその位置。ずれるときは上の手塗り版を使用）。 |
| `public_region_diff` | 画像上の小さなエリアを塗る → **そこだけ描き直し** → 差分画像（全体）＋ RGBA レイヤー。表情差分・小物の差し替え用。 |
| `public_subject_cutout` | **本体／武器／相手**を透過 RGBA に切り抜き、背景を埋めます。背景は動かさず本体だけ動かすアクション用。 |

追加の出力（MP4、GIF、静止画 PNG、Wallpaper Engine プロジェクト）はすべて最後のグループにあり、**既定でミュート**です。使うときはノードを選択して `Ctrl+M` で解除します。既定では HTML のみ出力されます。

### 手動マスク（`public_whole_image_manual`）

1. 画像を `ComfyUI/input` にコピーし、「完成画像」ノード**と** 4 つのマスク用 `LoadImage` ノードで同じ画像を選びます。
2. マスクノードを右クリック → **Open in MaskEditor**、その部位をブラシで塗って **Save**。画像欄が `clipspace/…painted-masked…` に変わるのを確認してください。
3. 髪と服はざっくり塗るだけで構いません。「マスク色精密化」ノードが塗った部分の主な色を取り、近くの似た色のピクセルを選びます（魔法の杖のような動作）。
4. まばたきには目のマスク、口パクには口のマスクも必要です。顔の角度には両方が必要です。

## ノード

| ノード | 機能 |
|---|---|
| シーン設定 | プリセット（パーティクル）、ムード、風の強さ、光源位置、**レイアウト（全体表示／埋める）**：縦長画像は既定で全体表示となり、両側は画像自身のぼかしで埋めるため切れません。 |
| 顔検出（アニメ） | 顔を見つけ、顔・目・口・頬のマスクを出力します（目と口は顔の枠から比率で推定）。`onnxruntime` と顔検出モデル（`ComfyUI/models/anime_face/model.onnx`、約 45 MB、`auto_download` にチェック）が必要です。画像タグ（WD14）は WD14 タガーノードを別途インストールしてください（本パックには含まれません）。 |
| シーンマップ | 背景から深度／水面／空のマップを作ります（深度画像を接続すると良好）。 |
| シーン組み立て（一枚絵） | 1 枚の画像（キャラ＋背景）。人物マスク→キャラレイヤー、揺れマスク→髪／服だけ揺れる、目／口レイヤー→まばたき／口パク。`motion_strength`・`root_fix_percent` で揺れ方を調整。 |
| シーン組み立て（背景＋キャラ） | 背景の上に別の透過立ち絵を配置します。 |
| 領域の切り出し | 任意の形のマスクの外接正方形（周囲を残すため 2.6 倍）をモデルに描き直させます。切り出し画像・マスク・復元情報を出力。回転は不要。 |
| 領域の貼り戻し | 描き直し結果をマスクで元画像に貼り戻します（縁はぼかし）。`only_changes` で実際に変わったピクセルだけ残せます。完成画像＋領域マスクを出力。 |
| 被写体の切り抜き | 本体／武器／相手のマスクから RGBA を切り抜き、OpenCV inpaint で背景を埋めます。武器と本体の接点を回転軸として出力。`opencv-python-headless` が必要。 |
| シーンレンダリング | HTML → mp4／webm／gif／webp／apng／frames／still（シームレスループ）。`playwright` と `ffmpeg` が必要。 |
| Wallpaper Engine 出力 | HTML → Wallpaper Engine のウェブ壁紙フォルダ。`projects\myprojects` へ直接コピーすることもできます。 |
| 揺れマスク整理 | 揺れマスクの結合／縮小／整理（肌を除外、小さな島を削除、輪郭帯）。 |
| マスク色精密化 | ざっくり塗ったブラシマスク → 色の近さで精密なマスクに。 |
| 顔の正立切り出し／顔の貼り戻し | 顔を正立させ（目→口の向き）、切り出し画像上で描き直し、貼り戻します。 |

### 領域の描き直しと被写体の切り抜き（`public_single_scene_faces`、`public_region_diff`、`public_subject_cutout`）

1. 画像を `ComfyUI/input` にコピーし、すべての `LoadImage` で同じ画像を選びます。
2. マスクノードを右クリック → **Open in MaskEditor** で塗り、**Save**。変えたい小さな範囲だけを塗ります（目／口そのもの。顔全体は不可）。
3. 口が開きすぎるときは denoise を 0.4 に下げるか小さく塗ります。武器・相手のマスクは既定でミュート。`Ctrl+M` で解除します（対応する保存ノードも）。

## インストール

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/yamasoo/ComfyUI-wallpaper-engine
pip install -r ComfyUI-wallpaper-engine/requirements.txt
# マスク／顔ノードには opencv も必要です（opencv-python が入っていれば不要）：
pip install opencv-python-headless
```

ComfyUI を完全に再起動してください（ワークフローの再実行では Python モジュールは再読み込みされません）。

MP4／GIF／PNG の出力には `pip install playwright`（と `playwright install chromium`）、および PATH 上の `ffmpeg` が必要です。

サンプルで使うモデル：Anima チェックポイント、`qwen_3_06b_base` テキストエンコーダ（type `lumina2`）、`qwen_image_vae`。立ち絵のワークフローには Anima の **RGBA** LoRA＋VAE も必要です。ローダーノードで手持ちのファイルを選んでください。

## Wallpaper Engine

「Wallpaper Engine 出力」ノードは `index.html`・`project.json`・`preview.jpg` を含むフォルダを書き出します。設定（プリセット、ムード、風、パーティクル量、視差、ブルーム、光線、霧、オートカメラ）は Wallpaper Engine の右側パネルに表示されます。

- **ファイルを「壁紙を作成」にドラッグしないでください。** WE は素材として扱い、設定パネルのない新規プロジェクトを作ってしまいます。
- **フォルダごと** `Wallpaper Engine\projects\myprojects\`（Steam 既定：`C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine\projects\myprojects\`）にコピーし、「インストール済み」を更新します。ノードの `projects_dir` にこのパスを入力すれば、自動でコピーされます。
- 「壁紙を開く → ファイルから開く」で `project.json` を選ぶ方法もあります。

## トラブルシューティング

- **新しいノードや入力が表示されない** — ComfyUI を完全に再起動してください。
- **「所選的遮罩是空的（選択したマスクが空です）」** — `LoadImage` がまだ `example.png` のままか、MaskEditor で *Save* を押していません。
- **ページ内のまばたき／口パクがグレーになっている** — 目／口レイヤーが接続されていないか、そのノードがミュートされています。
- **髪が動かない／動きすぎる** — `motion_strength` を上げ下げしてください。`root_fix_percent` は体に近い髪の根元を動かさない範囲です。
- **口が大きく開く／テカる** — 口の描き直しの `denoise` を下げる（0.4）か、口マスクを小さく塗ってください。

## 単体での利用

`scene_core.py` は ComfyUI なしでも動きます：

```bash
python scene_core.py build --bg bg.png --char char.png --out scene.html
```

## ライセンス

MIT（[LICENSE](LICENSE) を参照）。サンプルで使うモデル（Anima、Manga-Screentone のマスクモデルなど）には、それぞれ別のライセンスがあります。
