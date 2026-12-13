"""public workflow 的多語文字（繁體中文 zh-TW／English en／日本語 ja）。

make_public.py 以繁中為原稿；排版前由 localize() 把節點標題、方框標題換成指定語言，Note 內文用 NOTES 依語言取得。
找不到翻譯會直接 KeyError，測試會抓到漏翻。
"""

LANGS = ["en", "zh-TW", "ja"]
SUFFIX = {"en": "", "zh-TW": "_zh-TW", "ja": "_ja"}

# 繁中標題 -> (English, 日本語)
TR = {
    "VAE（RGBA）": ("VAE (RGBA)", "VAE（RGBA）"),
    "RGBA LoRA": ("RGBA LoRA", "RGBA LoRA"),
    "VAE（一般，背景用）": ("VAE (regular, for the background)", "VAE（通常・背景用）"),
    "模型取樣設定（背景，不套 RGBA LoRA）": ("Model sampling (background, no RGBA LoRA)", "モデルサンプリング設定（背景用・RGBA LoRA なし）"),
    "正向提示詞（描述人物）": ("Positive prompt (the character)", "ポジティブプロンプト（キャラクター）"),
    "負向提示詞": ("Negative prompt", "ネガティブプロンプト"),
    "取樣（立繪）": ("Sampling (sprite)", "サンプリング（立ち絵）"),
    "存檔（RGBA 透明 PNG，可直接當立繪）": ("Save (transparent RGBA PNG, ready to use as a sprite)", "保存（透過 RGBA PNG・そのまま立ち絵に使えます）"),
    "預覽（立繪）": ("Preview (sprite)", "プレビュー（立ち絵）"),
    "正向提示詞（背景）": ("Positive prompt (background)", "ポジティブプロンプト（背景）"),
    "負向提示詞（背景）": ("Negative prompt (background)", "ネガティブプロンプト（背景）"),
    "取樣（背景）": ("Sampling (background)", "サンプリング（背景）"),
    "放大到 1920×1080": ("Upscale to 1920×1080", "1920×1080 に拡大"),
    "存檔（背景）": ("Save (background)", "保存（背景）"),
    "背景深度（Depth Anything V2 Small）": ("Background depth (Depth Anything V2 Small)", "背景の深度（Depth Anything V2 Small）"),
    "深度 → 圖": ("Depth → image", "深度 → 画像"),
    "場景地圖": ("Scene maps", "シーンマップ"),
    "場景組裝（背景＋立繪＋特效）": ("Scene build (background + sprite + effects)", "シーン組み立て（背景＋立ち絵＋エフェクト）"),
    "HTML 路徑": ("HTML path", "HTML のパス"),
    "輸出 MP4 影片（無縫循環）（靜音）": ("Output MP4 video, seamless loop (muted)", "MP4 動画を出力・シームレスループ（ミュート）"),
    "輸出 GIF 動圖（無縫循環）（靜音）": ("Output GIF, seamless loop (muted)", "GIF アニメを出力・シームレスループ（ミュート）"),
    "輸出單張 PNG（靜音）": ("Output a single PNG (muted)", "静止画 PNG を出力（ミュート）"),
    "匯出 Wallpaper Engine 專案（靜音）": ("Export Wallpaper Engine project (muted)", "Wallpaper Engine プロジェクトを出力（ミュート）"),
    "說明": ("Notes", "説明"),
    "1 模型": ("1 Models", "1 モデル"),
    "2 立繪（透明背景）": ("2 Sprite (transparent background)", "2 立ち絵（背景透過）"),
    "3 背景（不含人物）": ("3 Background (no character)", "3 背景（キャラなし）"),
    "4 組合 → 自動特效 → 動態場景": ("4 Compose → automatic effects → animated scene", "4 合成 → 自動エフェクト → 動くシーン"),
    "其他輸出（預設全部靜音，要用時選取後按 Ctrl+M 解除）": ("Other outputs (all muted by default — select and press Ctrl+M to enable)",
                                          "その他の出力（すべて既定でミュート。使うときは選択して Ctrl+M で解除）"),
    "正向提示詞（人物＋場景）": ("Positive prompt (character + scene)", "ポジティブプロンプト（キャラクター＋背景）"),
    "存檔（完成圖）": ("Save (finished image)", "保存（完成画像）"),
    "人物遮罩（ISNet 動漫人物）": ("Person mask (ISNet anime segmentation)", "人物マスク（ISNet アニメ人物）"),
    "深度（Depth Anything V2 Small）": ("Depth (Depth Anything V2 Small)", "深度（Depth Anything V2 Small）"),
    "場景設定（預設／氣氛／風）": ("Scene config (preset / mood / wind)", "シーン設定（プリセット／ムード／風）"),
    "場景組裝（整張圖）": ("Scene build (whole image)", "シーン組み立て（一枚絵）"),
    "1 生成完成圖": ("1 Generate the finished image", "1 完成画像の生成"),
    "2 人物遮罩／深度（自動）→ 場景組裝": ("2 Person mask / depth (automatic) → scene build", "2 人物マスク／深度（自動）→ シーン組み立て"),
    "負向提示詞（重繪用）": ("Negative prompt (for repainting)", "ネガティブプロンプト（描き直し用）"),
    "完成圖（只選圖，不用塗）": ("Finished image (just pick the picture, no painting)", "完成画像（画像を選ぶだけ・塗り不要）"),
    "【頭髮】遮罩（MaskEditor 塗）": ("[Hair] mask (paint in MaskEditor)", "【髪】マスク（MaskEditor で塗る）"),
    "【衣服】遮罩（預設靜音）": ("[Clothes] mask (muted by default)", "【服】マスク（既定でミュート）"),
    "【眼睛】遮罩（MaskEditor 塗）": ("[Eyes] mask (paint in MaskEditor)", "【目】マスク（MaskEditor で塗る）"),
    "【嘴】遮罩（MaskEditor 塗）": ("[Mouth] mask (paint in MaskEditor)", "【口】マスク（MaskEditor で塗る）"),
    "擺動遮罩＝頭髮 ＋ 衣服（手塗，不做自動猜測）": ("Sway mask = hair + clothes (hand-painted, no auto guessing)", "揺れマスク＝髪＋服（手塗り・自動推定なし）"),
    "頭髮：色彩精修（粗塗即可）": ("Hair: color refine (a rough stroke is enough)", "髪：色による精密化（ざっくり塗るだけでOK）"),
    "衣服：色彩精修（隨衣服靜音）": ("Clothes: color refine (muted with the clothes)", "服：色による精密化（服と一緒にミュート）"),
    "擺動遮罩預覽（白＝會動）": ("Sway mask preview (white = moves)", "揺れマスクのプレビュー（白＝動く）"),
    "臉部轉正裁切（眼睛）": ("Face crop, upright (eyes)", "顔を正立させて切り出し（目）"),
    "擴張重繪範圍": ("Grow the repaint area", "描き直し範囲を拡張"),
    "重繪提示詞（眼睛）": ("Repaint prompt (eyes)", "描き直しプロンプト（目）"),
    "重繪（眼睛）": ("Repaint (eyes)", "描き直し（目）"),
    "臉部貼回（眼睛）": ("Face paste (eyes)", "顔の貼り戻し（目）"),
    "臉部轉正裁切（嘴）": ("Face crop, upright (mouth)", "顔を正立させて切り出し（口）"),
    "重繪提示詞（嘴）": ("Repaint prompt (mouth)", "描き直しプロンプト（口）"),
    "負向提示詞（嘴：不要反光／牙齒／過大開口）": ("Negative prompt (mouth: no glare / teeth / wide opening)", "ネガティブプロンプト（口：反射・歯・開きすぎを抑える）"),
    "重繪（嘴）": ("Repaint (mouth)", "描き直し（口）"),
    "臉部貼回（嘴）": ("Face paste (mouth)", "顔の貼り戻し（口）"),
    "1 完成圖 → 人物遮罩／深度（自動）→ 場景組裝": ("1 Finished image → person mask / depth (automatic) → scene build", "1 完成画像 → 人物マスク／深度（自動）→ シーン組み立て"),
    "2 手塗頭髮／衣服 → 色彩精修 → 擺動遮罩": ("2 Paint hair / clothes → color refine → sway mask", "2 髪／服を手塗り → 色による精密化 → 揺れマスク"),
    "3 手塗眼睛／嘴 → 眼口重繪": ("3 Paint eyes / mouth → repaint eyes and mouth", "3 目／口を手塗り → 目と口の描き直し"),
    "4 重繪用模型": ("4 Model for repainting", "4 描き直し用モデル"),
}


def tr(s, lang):
    if lang == "zh-TW":
        return s
    en, ja = TR[s]
    return en if lang == "en" else ja


FILES = {
    "zh-TW": "【需要的檔案】\n• diffusion_models/{UNET}（Anima；請在節點選你自己的 Anima 檢查點）\n• text_encoders/{CLIP}（type: lumina2）\n• vae/{VAE}\n",
    "en": "[Required files]\n• diffusion_models/{UNET} (Anima — pick your own Anima checkpoint in the node)\n• text_encoders/{CLIP} (type: lumina2)\n• vae/{VAE}\n",
    "ja": "【必要なファイル】\n• diffusion_models/{UNET}（Anima。ノードで手持ちの Anima チェックポイントを選んでください）\n• text_encoders/{CLIP}（type: lumina2）\n• vae/{VAE}\n",
}

NOTES = {
    "sprite": {
        "zh-TW": "【立繪＋背景 → 動態場景（全自動）】一次按下去：\n"
                 "① 用 Anima RGBA 版生成透明背景全身立繪（存成 RGBA PNG，可直接當視覺小說立繪）\n"
                 "② 用同一個 Anima 另外生成一張不含人物的背景（放大到 1920×1080）\n"
                 "③ 背景深度（Manga-Screentone 的 Depth Anything V2）→ 場景地圖，再和立繪一起組成動態場景 HTML：視差、光線、霧、粒子、風、立繪呼吸。\n"
                 "• 預設只輸出 HTML（output/scene/scene_sprite/scene_sprite.html）；MP4、GIF、單張 PNG、Wallpaper Engine 專案在最下面的區段，全部預設靜音，要用時選取後按 Ctrl+M。\n"
                 "• MP4／GIF／PNG 需要 pip install playwright（＋Chromium）與 ffmpeg。\n"
                 "• 匯出 Wallpaper Engine 時，在節點填 WE 的 projects\\myprojects 路徑就會直接複製過去；千萬不要把檔案拖進 WE 的「建立桌布」。\n"
                 "• 特效預設值在「場景組裝」節點（預設、氣氛、風、光源位置、立繪位置與大小），立繪站姿；要坐、臥、躺請在 pose 選。\n"
                 "• 立繪提示詞保留 transparent background；背景提示詞可改成你要的場景，建議寫 no humans。\n\n{FILES}"
                 "• loras/{RGBA_LORA}、vae/{RGBA_VAE}：Anima RGBA 版（透明度由這組 LoRA＋VAE 產生）。立繪用 RGBA VAE，背景用一般 VAE，所以有兩個 VAE 載入器。\n"
                 "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone\n"
                 "• 取樣設定（30 步、cfg 4、er_sde）是一般 Anima 的常用值，換成你的微調模型時請照模型建議調整。",
        "en": "[Sprite + background → animated scene, fully automatic] One click does everything:\n"
              "1) Generates a full-body sprite with a transparent background using Anima's RGBA variant (saved as an RGBA PNG you can use directly as a visual-novel sprite).\n"
              "2) Generates a separate background with no character using the same Anima (upscaled to 1920×1080).\n"
              "3) Background depth (Depth Anything V2 via Manga-Screentone) → scene maps → composes the sprite and background into an animated-scene HTML: parallax, light rays, mist, particles, wind and sprite breathing.\n"
              "• Only the HTML is written by default (output/scene/scene_sprite/scene_sprite.html). MP4, GIF, single PNG and the Wallpaper Engine project are in the last section and ALL muted by default — select them and press Ctrl+M to enable.\n"
              "• MP4 / GIF / PNG need `pip install playwright` (+ Chromium) and ffmpeg.\n"
              "• For Wallpaper Engine, enter your projects\\myprojects folder in the node and the project is copied there. Never drag the files into WE's \"Create Wallpaper\".\n"
              "• Effect defaults live in the Scene build node (preset, mood, wind, light position, sprite position and size). The sprite stands; pick sit / recline / lie in `pose`.\n"
              "• Keep `transparent background` in the sprite prompt; edit the background prompt to taste and keep `no humans`.\n\n{FILES}"
              "• loras/{RGBA_LORA}, vae/{RGBA_VAE}: the Anima RGBA LoRA + VAE (they produce the transparency). The sprite uses the RGBA VAE and the background the regular VAE, hence two VAE loaders.\n"
              "• Manga-Screentone: https://github.com/yamasoo/ComfyUI-Manga-Screentone\n"
              "• Sampler settings (30 steps, cfg 4, er_sde) are common Anima values — follow your model's recommendations if you use a fine-tune.",
        "ja": "【立ち絵＋背景 → 動くシーン（全自動）】ワンクリックで次を実行します：\n"
              "① Anima の RGBA 版で背景透過の全身立ち絵を生成（RGBA PNG として保存。そのままビジュアルノベルの立ち絵に使えます）\n"
              "② 同じ Anima でキャラのいない背景を別に生成（1920×1080 に拡大）\n"
              "③ 背景の深度（Manga-Screentone 経由の Depth Anything V2）→ シーンマップ。立ち絵と合わせて動くシーン HTML を作ります：視差・光線・霧・パーティクル・風・立ち絵の呼吸。\n"
              "• 既定では HTML のみ出力します（output/scene/scene_sprite/scene_sprite.html）。MP4・GIF・静止画 PNG・Wallpaper Engine プロジェクトは最後のセクションにあり、すべて既定でミュート。使うときは選択して Ctrl+M で解除します。\n"
              "• MP4／GIF／PNG には pip install playwright（＋Chromium）と ffmpeg が必要です。\n"
              "• Wallpaper Engine へは、ノードに projects\\myprojects のパスを入力するとそこへコピーされます。WE の「壁紙を作成」にファイルをドラッグしないでください。\n"
              "• エフェクトの既定値は「シーン組み立て」ノードにあります（プリセット・ムード・風・光源位置・立ち絵の位置とサイズ）。立ち絵は立ち姿で、座り・寝そべりは pose で選びます。\n"
              "• 立ち絵のプロンプトには transparent background を残してください。背景のプロンプトは自由に変更できます（no humans 推奨）。\n\n{FILES}"
              "• loras/{RGBA_LORA}、vae/{RGBA_VAE}：Anima RGBA 版の LoRA＋VAE（透過はこの組み合わせで生成されます）。立ち絵は RGBA VAE、背景は通常の VAE を使うため VAE ローダーが 2 つあります。\n"
              "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone\n"
              "• サンプラー設定（30 ステップ、cfg 4、er_sde）は一般的な Anima の値です。派生モデルでは推奨設定に合わせてください。",
    },
    "auto": {
        "zh-TW": "【整張圖・全自動】一次按下去：畫圖 → 人物遮罩＋深度 → 動態場景 HTML。\n"
                 "• 人物遮罩、深度用 Manga-Screentone（ISNet 動漫人物、Depth Anything V2）；模型第一次會自動下載。人物遮罩抓不到時只做視差與粒子。\n"
                 "• 不處理頭髮、眼睛、嘴：人物整層只做輕微呼吸與擺動。要精準的頭髮／眼口／衣服擺動，用 public_whole_image_manual。\n"
                 "• 預設只輸出 HTML（output/scene/scene_whole/scene_whole.html），完成圖存在 output/scene/whole/。MP4、GIF、單張 PNG、Wallpaper Engine 在最下面，全部預設靜音（選取後 Ctrl+M 解除）。\n"
                 "• 匯出 Wallpaper Engine 時，在節點填 WE 的 projects\\myprojects 路徑就會直接複製過去；千萬不要把檔案拖進 WE 的「建立桌布」。\n\n{FILES}"
                 "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
        "en": "[Whole image, fully automatic] One click: generate a picture → person mask + depth → animated-scene HTML.\n"
              "• The person mask and depth come from Manga-Screentone (ISNet anime segmentation, Depth Anything V2); models download on first use. If no person is found, only parallax and particles are applied.\n"
              "• Hair, eyes and mouth are NOT handled: the whole character layer only breathes and sways slightly. For precise hair / eye / mouth / clothes motion use public_whole_image_manual.\n"
              "• Only the HTML is written by default (output/scene/scene_whole/scene_whole.html); the finished image is saved in output/scene/whole/. MP4, GIF, single PNG and Wallpaper Engine are at the bottom, all muted by default (select + Ctrl+M to enable).\n"
              "• For Wallpaper Engine, enter your projects\\myprojects folder in the node and the project is copied there. Never drag the files into WE's \"Create Wallpaper\".\n\n{FILES}"
              "• Manga-Screentone: https://github.com/yamasoo/ComfyUI-Manga-Screentone",
        "ja": "【一枚絵・全自動】ワンクリック：画像生成 → 人物マスク＋深度 → 動くシーン HTML。\n"
              "• 人物マスクと深度は Manga-Screentone（ISNet アニメ人物、Depth Anything V2）を使います。モデルは初回に自動ダウンロードされます。人物が検出できない場合は視差とパーティクルのみになります。\n"
              "• 髪・目・口は処理しません。人物レイヤー全体がわずかに呼吸・揺れるだけです。髪／目口／服を細かく動かすなら public_whole_image_manual を使ってください。\n"
              "• 既定では HTML のみ出力します（output/scene/scene_whole/scene_whole.html）。完成画像は output/scene/whole/ に保存されます。MP4・GIF・静止画 PNG・Wallpaper Engine は最下部にあり、すべて既定でミュート（選択して Ctrl+M で解除）。\n"
              "• Wallpaper Engine へは、ノードに projects\\myprojects のパスを入力するとそこへコピーされます。WE の「壁紙を作成」にファイルをドラッグしないでください。\n\n{FILES}"
              "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    },
    "manual": {
        "zh-TW": "【整張圖・手動遮罩】輸入一張現成的圖，自己塗頭髮、眼睛、嘴、衣服四個遮罩。\n"
                 "1. 把圖複製到 ComfyUI/input。「完成圖」和四個遮罩 LoadImage 都選同一張。\n"
                 "2. 四個遮罩各自右鍵 Open in MaskEditor，用筆刷塗出該部位，按 Save（影像欄會變成 clipspace/…painted-masked…）。形狀不限，橫躺側躺也可以。\n"
                 "   頭髮：風會吹動的髮絲；眼睛、嘴：眨眼與開口的位置；衣服：裙擺、緞帶等（預設靜音，要用時按 Ctrl+M 解除）。\n"
                 "   頭髮和衣服只要「大略塗過」：後面的「色彩精修」節點會取塗抹區的主要顏色，在附近找顏色相近的像素當作精確遮罩（類似魔術棒）。漏到背景就把 tolerance 調小，選不滿就調大；塗得很準的話可把 mode 改成「只收緊」。\n"
                 "3. 擺動範圍只吃你塗的頭髮（＋衣服），不做任何自動猜測；眼睛遮罩和嘴遮罩會自動算出臉的角度、轉正、重繪、貼回。\n"
                 "• 眨眼只要塗眼睛、開口要再塗嘴；臉的角度要眼和嘴兩個都塗才算得出，只塗一個就以 0 度處理。\n"
                 "• 人物遮罩與深度仍是自動（Manga-Screentone），因為整張圖要拆出人物層。\n"
                 "• 場景組裝的 motion_strength（擺動強度）和 root_fix_percent（髮根固定，離身體多近以內不動）可以調整擺動的感覺。\n"
                 "• 重繪用最下方的 Anima 模型載入器，提示詞可改。眼睛 denoise 0.7、擴張 16 像素；嘴 denoise 0.5、擴張 8 像素，並有專用負向提示詞壓住反光、牙齒、過大開口。嘴還是太大就再調低嘴的 denoise（0.4）或把嘴遮罩塗小一點。\n"
                 "• 預設只輸出 HTML；MP4、GIF、單張 PNG、Wallpaper Engine 在最下面，全部預設靜音。匯出 Wallpaper Engine 時填 projects\\myprojects 路徑，不要把檔案拖進「建立桌布」。\n\n{FILES}"
                 "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
        "en": "[Whole image, hand-painted masks] Start from an existing picture and paint four masks yourself: hair, eyes, mouth, clothes.\n"
              "1. Copy the picture to ComfyUI/input. Pick the same picture in the \"Finished image\" node and in all four mask LoadImage nodes.\n"
              "2. Right-click each mask node → Open in MaskEditor, paint that part with the brush and press Save (the image field becomes clipspace/…painted-masked…). Any shape works, including lying or side-lying poses.\n"
              "   Hair: strands that should blow in the wind. Eyes / mouth: where it blinks and where it opens. Clothes: skirt hem, ribbons, … (muted by default — press Ctrl+M to enable).\n"
              "   Hair and clothes only need a ROUGH stroke: the color-refine node samples the main colors under your stroke and selects similar-colored pixels nearby (like a magic wand). Lower `tolerance` if it leaks into the background, raise it if it misses parts; switch `mode` to \"shrink only\" if you painted precisely.\n"
              "3. The sway area uses only the hair (+ clothes) you painted, with no automatic guessing. The eye and mouth masks are used to compute the face angle, rotate the face upright, repaint it and paste it back.\n"
              "• Blinking needs only the eyes; opening the mouth also needs the mouth. The face angle needs BOTH (with only one, 0° is assumed).\n"
              "• The person mask and depth are still automatic (Manga-Screentone) because the whole picture must be split into a character layer.\n"
              "• `motion_strength` and `root_fix_percent` (keeps hair still near the body) on the Scene build node tune how the sway feels.\n"
              "• Repainting uses the Anima loader at the bottom; edit the prompts. Eyes: denoise 0.7, grow 16 px. Mouth: denoise 0.5, grow 8 px, with its own negative prompt against glare, teeth and wide openings. If the mouth is still too big, lower its denoise (0.4) or paint a smaller mouth mask.\n"
              "• Only the HTML is written by default; MP4, GIF, single PNG and Wallpaper Engine are at the bottom, all muted. For Wallpaper Engine enter your projects\\myprojects folder; never drag the files into \"Create Wallpaper\".\n\n{FILES}"
              "• Manga-Screentone: https://github.com/yamasoo/ComfyUI-Manga-Screentone",
        "ja": "【一枚絵・手動マスク】既存の画像を入力し、髪・目・口・服の 4 つのマスクを自分で塗ります。\n"
              "1. 画像を ComfyUI/input にコピーし、「完成画像」と 4 つのマスク用 LoadImage のすべてで同じ画像を選びます。\n"
              "2. 各マスクノードを右クリック → Open in MaskEditor でその部位をブラシで塗り、Save を押します（画像欄が clipspace/…painted-masked… に変わります）。形は自由で、横たわったポーズや横向きでも使えます。\n"
              "   髪：風でなびかせたい毛先。目・口：まばたきと口の開閉の位置。服：スカートの裾やリボンなど（既定でミュート。使うときは Ctrl+M で解除）。\n"
              "   髪と服は「ざっくり」塗るだけで構いません。後ろの「色による精密化」ノードが塗った部分の主な色を取り、近くの似た色のピクセルを選びます（魔法の杖のような動作）。背景に漏れるときは tolerance を下げ、足りないときは上げます。正確に塗った場合は mode を「縮小のみ」にします。\n"
              "3. 揺れる範囲は、塗った髪（＋服）だけを使い、自動推定は一切しません。目と口のマスクから顔の角度を計算し、顔を正立させて描き直し、貼り戻します。\n"
              "• まばたきは目だけ、口を開けるには口も塗ります。顔の角度は目と口の両方が必要です（片方だけなら 0° とみなします）。\n"
              "• 人物マスクと深度は自動のままです（Manga-Screentone）。一枚絵からキャラクターレイヤーを分離するためです。\n"
              "• シーン組み立ての motion_strength（揺れの強さ）と root_fix_percent（体に近い毛の根元を動かさない範囲）で揺れ方を調整できます。\n"
              "• 描き直しには最下部の Anima ローダーを使います。プロンプトは変更できます。目は denoise 0.7・拡張 16 px、口は denoise 0.5・拡張 8 px で、反射・歯・開きすぎを抑える専用のネガティブプロンプトがあります。口がまだ大きいときは denoise を 0.4 に下げるか、口マスクを小さく塗ってください。\n"
              "• 既定では HTML のみ出力します。MP4・GIF・静止画 PNG・Wallpaper Engine は最下部にあり、すべて既定でミュート。Wallpaper Engine へは projects\\myprojects のパスを入力し、「壁紙を作成」にはドラッグしないでください。\n\n{FILES}"
              "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    },
}


# ───────────── 區域重繪／主體切出（public_single_scene_faces、public_region_diff、public_subject_cutout）─────────────
TR.update({
    "區域裁切（眼睛）": ("Region crop (eyes)", "領域の切り出し（目）"),
    "區域貼回（眼睛）": ("Region paste (eyes)", "領域の貼り戻し（目）"),
    "區域裁切（嘴）": ("Region crop (mouth)", "領域の切り出し（口）"),
    "區域貼回（嘴）": ("Region paste (mouth)", "領域の貼り戻し（口）"),
    "區域裁切（差分區域）": ("Region crop (diff area)", "領域の切り出し（差分エリア）"),
    "區域貼回（差分區域）": ("Region paste (diff area)", "領域の貼り戻し（差分エリア）"),
    "重繪提示詞（差分區域）": ("Repaint prompt (diff area)", "描き直しプロンプト（差分エリア）"),
    "重繪（差分區域）": ("Repaint (diff area)", "描き直し（差分エリア）"),
    "3 手塗眼睛／嘴 → 區域重繪": ("3 Paint eyes / mouth → region repaint", "3 目／口を手塗り → 領域の描き直し"),
    "3 重繪用模型": ("3 Model for repainting", "3 描き直し用モデル"),
    "1 圖＋要重繪的地方（MaskEditor 塗）": ("1 Picture + the area to repaint (paint in MaskEditor)", "1 画像＋描き直すエリア（MaskEditor で塗る）"),
    "原圖": ("Original image", "元画像"),
    "【差分區域】遮罩（MaskEditor 塗）": ("[Diff area] mask (paint in MaskEditor)", "【差分エリア】マスク（MaskEditor で塗る）"),
    "2 局部重繪 → 差分圖": ("2 Local repaint → diff image", "2 部分描き直し → 差分画像"),
    "3 透明圖層（RGBA 圖層）": ("3 Transparent layer (RGBA)", "3 透過レイヤー（RGBA）"),
    "存檔（差分圖：只有區域被換掉）": ("Save (diff image: only the area is replaced)", "保存（差分画像：エリアのみ差し替え）"),
    "區域遮罩反相（給透明度用）": ("Invert area mask (for transparency)", "エリアマスクを反転（透明度用）"),
    "合成透明圖層（RGBA）": ("Compose transparent layer (RGBA)", "透過レイヤーを合成（RGBA）"),
    "存檔（RGBA 圖層：區域以外透明）": ("Save (RGBA layer: transparent outside the area)", "保存（RGBA レイヤー：エリア外は透明）"),
    "1 圖 → 主體遮罩（自動）": ("1 Picture → subject mask (automatic)", "1 画像 → 被写体マスク（自動）"),
    "2 手塗武器／對手遮罩（預設靜音）": ("2 Paint weapon / foe masks (muted by default)", "2 武器／相手のマスクを手塗り（既定でミュート）"),
    "【武器】遮罩（預設靜音）": ("[Weapon] mask (muted by default)", "【武器】マスク（既定でミュート）"),
    "【對手】遮罩（預設靜音）": ("[Foe] mask (muted by default)", "【相手】マスク（既定でミュート）"),
    "3 切出 → 存檔": ("3 Cut out → save", "3 切り抜き → 保存"),
    "主體切出（主體／武器／對手）": ("Subject cutout (subject / weapon / foe)", "被写体の切り抜き（本体／武器／相手）"),
    "存檔（補好的背景）": ("Save (background with the subject filled in)", "保存（被写体を埋めた背景）"),
    "存檔（主體 RGBA）": ("Save (subject RGBA)", "保存（本体 RGBA）"),
    "存檔（武器 RGBA，預設靜音）": ("Save (weapon RGBA, muted by default)", "保存（武器 RGBA・既定でミュート）"),
    "存檔（對手 RGBA，預設靜音）": ("Save (foe RGBA, muted by default)", "保存（相手 RGBA・既定でミュート）"),
    "武器轉軸（握把位置 x,y）": ("Weapon pivot (grip position x,y)", "武器の回転軸（グリップ位置 x,y）"),
    "3 臉部偵測 → 眼睛／嘴 → 區域重繪": ("3 Face detection → eyes / mouth → region repaint", "3 顔検出 → 目／口 → 領域の描き直し"),
    "臉部偵測（動漫：自動找出眼睛、嘴）": ("Face detect (anime: finds the eyes and mouth automatically)", "顔検出（アニメ：目と口を自動で検出）"),
    "眼睛位置預覽（白＝會被重繪）": ("Eyes position preview (white = repainted)", "目の位置プレビュー（白＝描き直し）"),
})
NOTES["single_faces"] = {
    "zh-TW": "【單圖動態場景（自動遮罩＋眼口）】一張現成的圖 → 人物遮罩＋深度（自動）→ 筆刷塗眼睛、嘴 → 重繪閉眼、張嘴 → 動態場景 HTML。\n"
             "1. 把圖複製到 ComfyUI/input，「完成圖」和兩個遮罩 LoadImage 都選同一張。\n"
             "2. 眼睛、嘴的遮罩各自右鍵 Open in MaskEditor，用筆刷塗出位置（斜的、不規則都可以，只塗眼睛／嘴本身，不要塗整張臉），按 Save。\n"
             "3. 「區域裁切」取遮罩外接正方形放大 2.6 倍給模型看周圍，重繪後「區域貼回」把結果放回原位；眼睛開「只留改過的地方」，閉眼以外的膚色不會跟著閃。\n"
             "• 和 public_whole_image_manual 的差別：那張會算臉的角度、把臉轉正，眼和嘴要成對塗；這張不轉正，眼、嘴可以只塗其中一個，形狀自由，節點也能用在其他部位（見 public_region_diff）。\n"
             "• 嘴太大就把嘴的 denoise 調低（0.4）或把嘴遮罩塗小一點。人物遮罩抓不到時眼口不會動（只有人物層才有眨眼與說話）。\n"
             "• 預設只輸出 HTML；MP4、GIF、單張 PNG、Wallpaper Engine 在最下面，全部預設靜音。\n\n{FILES}"
             "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    "en": "[Single-image animated scene (auto mask + eyes & mouth)] An existing picture → person mask + depth (automatic) → brush the eyes and mouth → repaint closed eyes / open mouth → animated-scene HTML.\n"
          "1. Copy the picture to ComfyUI/input and pick the same picture in the \"Finished image\" node and in both mask LoadImage nodes.\n"
          "2. Right-click each mask node → Open in MaskEditor, paint the eyes / mouth with the brush (slanted or irregular is fine; paint only the eyes / mouth themselves, not the whole face) and press Save.\n"
          "3. \"Region crop\" takes the square around the mask, enlarged 2.6× so the model sees the surroundings; after repainting, \"Region paste\" puts the result back. For the eyes, \"only_changes\" is on so the skin around the closed eyes does not flicker.\n"
          "• Difference from public_whole_image_manual: that one computes the face angle and rotates the face upright, so eyes and mouth must be painted as a pair. This one does not rotate: you may paint only one of them, any shape works, and the nodes can be used for other parts too (see public_region_diff).\n"
          "• If the mouth opens too wide, lower the mouth denoise (0.4) or paint a smaller mouth mask. If no person is found, eyes and mouth do not move (only the character layer blinks and talks).\n"
          "• Only the HTML is written by default; MP4, GIF, single PNG and Wallpaper Engine are at the bottom, all muted.\n\n{FILES}"
          "• Manga-Screentone: https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    "ja": "【単一画像の動くシーン（自動マスク＋目口）】既存の画像 → 人物マスク＋深度（自動）→ 目と口をブラシで塗る → 閉じ目・開口を描き直し → 動くシーン HTML。\n"
          "1. 画像を ComfyUI/input にコピーし、「完成画像」と 2 つのマスク用 LoadImage で同じ画像を選びます。\n"
          "2. 目・口のマスクノードを右クリック → Open in MaskEditor で位置をブラシで塗り（斜めや不規則でも可。目／口そのものだけを塗り、顔全体は塗らない）、Save を押します。\n"
          "3. 「領域の切り出し」はマスクの外接正方形を 2.6 倍に広げてモデルに周囲を見せ、描き直し後に「領域の貼り戻し」で元の位置へ戻します。目は「only_changes」をオンにしてあり、閉じ目以外の肌がちらつきません。\n"
          "• public_whole_image_manual との違い：あちらは顔の角度を計算して顔を正立させるため、目と口をペアで塗る必要があります。こちらは回転させないので、片方だけでも構わず、形も自由で、ほかの部位にも使えます（public_region_diff を参照）。\n"
          "• 口が開きすぎるときは口の denoise を 0.4 に下げるか、口マスクを小さく塗ってください。人物が検出できないと目口は動きません（まばたき・口パクは人物レイヤーのみ）。\n"
          "• 既定では HTML のみ出力します。MP4・GIF・静止画 PNG・Wallpaper Engine は最下部にあり、すべて既定でミュート。\n\n{FILES}"
          "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
}
NOTES["single_faces_auto"] = {
    "zh-TW": "【單圖動態場景（自動偵測眼口，完全不用塗）】一張現成的圖 → 人物遮罩＋深度（自動）→ 臉部偵測找出眼睛、嘴 → 重繪閉眼、張嘴 → 動態場景 HTML。\n"
             "1. 把圖複製到 ComfyUI/input，「完成圖」選那張。\n"
             "2. 第一次使用需要臉框模型（約 45 MB）：「臉部偵測」節點的 auto_download 預設開著，會自動下載到 ComfyUI/models/anime_face/model.onnx；也可以自己放進去。需要 onnxruntime（pip install onnxruntime）。\n"
             "3. 眼睛、嘴的位置是由臉框按動漫臉的比例推算的「大致位置」。看「眼睛位置預覽」：框到眼睛就行；偏了或臉很側、很小，就改用 public_single_scene_faces（手塗遮罩）。\n"
             "• 圖裡有多張臉時預設用最大的那張；要全部都處理，把 which 改成「全部的臉」。找不到臉就調低 threshold。\n"
             "• 想把圖片標籤（WD14）也串進來，可以另外裝 WD14 標籤節點（例如 ComfyUI-WD14-Tagger），本套件不內建。\n"
             "• 預設只輸出 HTML；MP4、GIF、單張 PNG、Wallpaper Engine 在最下面，全部預設靜音。\n\n{FILES}"
             "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    "en": "[Single-image animated scene (eyes & mouth found automatically, no painting)] An existing picture → person mask + depth (automatic) → face detection finds the eyes and mouth → repaint closed eyes / open mouth → animated-scene HTML.\n"
          "1. Copy the picture to ComfyUI/input and pick it in the \"Finished image\" node.\n"
          "2. The first run needs the face-box model (about 45 MB): auto_download on the \"Face detect\" node is on by default and saves it to ComfyUI/models/anime_face/model.onnx; you can also place it there yourself. It needs onnxruntime (pip install onnxruntime).\n"
          "3. The eyes and mouth are estimated from the face box using typical anime-face proportions, so they are approximate. Check the \"eyes position preview\": if the white area covers the eyes, you are fine; if it is off (strongly turned or tiny faces), use public_single_scene_faces (hand-painted masks) instead.\n"
          "• With several faces the largest one is used; set which to \"all faces\" to process every face. If no face is found, lower the threshold.\n"
          "• To bring WD14 image tags into the graph, install a WD14 tagger node separately (for example ComfyUI-WD14-Tagger); this pack does not include one.\n"
          "• Only the HTML is written by default; MP4, GIF, single PNG and Wallpaper Engine are at the bottom, all muted.\n\n{FILES}"
          "• Manga-Screentone: https://github.com/yamasoo/ComfyUI-Manga-Screentone",
    "ja": "【単一画像の動くシーン（目口を自動検出・塗り不要）】既存の画像 → 人物マスク＋深度（自動）→ 顔検出で目と口を特定 → 閉じ目・開口を描き直し → 動くシーン HTML。\n"
          "1. 画像を ComfyUI/input にコピーし、「完成画像」で選びます。\n"
          "2. 初回は顔検出モデル（約 45 MB）が必要です：「顔検出」ノードの auto_download は既定でオンで、ComfyUI/models/anime_face/model.onnx に自動保存されます。自分で置いても構いません。onnxruntime（pip install onnxruntime）が必要です。\n"
          "3. 目と口の位置は、顔の枠からアニメ顔の一般的な比率で推定した「おおよその位置」です。「目の位置プレビュー」で白い領域が目に重なっていれば OK。ずれている（横向き・極端に小さい顔など）場合は public_single_scene_faces（手塗りマスク）を使ってください。\n"
          "• 複数の顔があるときは最大のものを使います。すべて処理するには which を「全部の顔」に。顔が見つからないときは threshold を下げてください。\n"
          "• WD14 のタグを使いたい場合は、WD14 タガーノード（例：ComfyUI-WD14-Tagger）を別途インストールしてください。本パックには含まれません。\n"
          "• 既定では HTML のみ出力します。MP4・GIF・静止画 PNG・Wallpaper Engine は最下部にあり、すべて既定でミュート。\n\n{FILES}"
          "• Manga-Screentone：https://github.com/yamasoo/ComfyUI-Manga-Screentone",
}
NOTES["region_diff"] = {
    "zh-TW": "【局部重繪 → 差分圖】在圖上用筆刷塗出「要改的地方」，只重繪那一塊，其他像素完全不變。AVG／視覺小說的表情差分、手上的小物件、衣物破損等都能用。\n"
             "1. 把圖複製到 ComfyUI/input，「原圖」和「差分區域」兩個 LoadImage 都選同一張。\n"
             "2. 差分區域右鍵 Open in MaskEditor，塗出要改的地方（斜的、不規則都可以；只塗要改的那一小塊，臉部表情只塗眼睛或嘴，不要塗整張臉），按 Save。\n"
             "3. 改「重繪提示詞」（例：closed eyes、smile、blush、angry）。重繪強度（denoise）0.4–0.65：太低看不出來、太高會整塊重畫。\n"
             "• 輸出兩張：差分圖（整張圖，只有區域被換掉）和 RGBA 圖層（區域以外透明）。要把差分只留變化的地方，把「區域貼回」的 only_changes 打開。\n"
             "• 區域越小越準；超過整張圖一成以上的區域通常會畫壞。\n\n{FILES}",
    "en": "[Local repaint → diff image] Brush the \"area to change\" on the picture and repaint only that area; every other pixel stays exactly the same. Use it for expression diffs, small held items, clothing damage and similar in AVG / visual novels.\n"
          "1. Copy the picture to ComfyUI/input and pick the same picture in both the \"Original image\" and \"Diff area\" LoadImage nodes.\n"
          "2. Right-click the diff-area node → Open in MaskEditor, paint the area to change (slanted or irregular is fine; paint only that small area — for expressions just the eyes or the mouth, not the whole face) and press Save.\n"
          "3. Edit the \"Repaint prompt\" (e.g. closed eyes, smile, blush, angry). Denoise 0.4–0.65: too low shows nothing, too high repaints the whole block.\n"
          "• Two outputs: the diff image (the whole picture, only the area replaced) and an RGBA layer (transparent outside the area). To keep only the pixels that really changed, turn on only_changes on \"Region paste\".\n"
          "• The smaller the area, the better; areas above roughly 10% of the picture usually come out badly.\n\n{FILES}",
    "ja": "【部分描き直し → 差分画像】画像上で「変えたい場所」をブラシで塗り、そこだけを描き直します。ほかのピクセルはまったく変わりません。AVG／ビジュアルノベルの表情差分、手に持つ小物、服の破れなどに使えます。\n"
          "1. 画像を ComfyUI/input にコピーし、「元画像」と「差分エリア」の LoadImage で同じ画像を選びます。\n"
          "2. 差分エリアのノードを右クリック → Open in MaskEditor で変えたい場所を塗り（斜めや不規則でも可。変えたい小さな範囲だけ。表情なら目か口だけで、顔全体は塗らない）、Save を押します。\n"
          "3. 「描き直しプロンプト」を編集します（例：closed eyes, smile, blush, angry）。denoise は 0.4〜0.65：低すぎると変化が見えず、高すぎるとブロック全体が描き直されます。\n"
          "• 出力は 2 つ：差分画像（全体の画像でエリアだけ差し替え）と RGBA レイヤー（エリア外は透明）。実際に変わったピクセルだけ残したい場合は「領域の貼り戻し」の only_changes をオンにします。\n"
          "• エリアは小さいほど安定します。画像の約 1 割を超えるエリアはたいてい崩れます。\n\n{FILES}",
}
NOTES["subject_cutout"] = {
    "zh-TW": "【主體切出（動作戲）】把主體、武器、對手各切成去背圖（RGBA PNG），並把原位置補成背景。給 AVG 動作場景的「主體位移」用：背景不動，人物／武器／對手單獨移動、換姿勢。\n"
             "1. 把圖複製到 ComfyUI/input，「完成圖」選那張；主體用 Manga-Screentone 的人物遮罩自動抓（第一次會自動下載模型）。機體、非人物主體請改接手塗遮罩。\n"
             "2. 武器（刀劍槍）、對手要手塗：把「武器」「對手」遮罩的 LoadImage 解除靜音（Ctrl+M），右鍵 Open in MaskEditor 塗好按 Save，再把對應的「存檔」節點也解除靜音。武器要塗到握住的那隻手：握把（武器和主體相接處）就是它揮動的轉軸，位置從「武器轉軸」輸出看。\n"
             "3. 輸出：補好的背景、主體 RGBA、武器 RGBA、對手 RGBA。武器會從主體裡扣掉，所以主體圖上不會有武器。\n"
             "• 補背景用 OpenCV inpaint（快速但粗糙，背景細節多時會糊）；背景要更好看可以拿補好的圖再局部重繪。\n"
             "• 需要 opencv-python-headless。",
    "en": "[Subject cutout (action scenes)] Cut the subject, the weapon and the foe into transparent cutouts (RGBA PNG) and fill the vacated spots with background. For the AVG action scenes' \"subject motion\": the background stays still while the character / weapon / foe move and swap poses on their own.\n"
          "1. Copy the picture to ComfyUI/input and pick it in the \"Finished image\" node; the subject is found automatically with Manga-Screentone's person mask (the model downloads on first use). For mechs or other non-human subjects, plug in a hand-painted mask instead.\n"
          "2. The weapon (sword / gun) and the foe are hand-painted: un-mute their mask LoadImage nodes (Ctrl+M), right-click → Open in MaskEditor, paint and press Save, then un-mute the matching Save nodes too. Paint the weapon down to the hand that holds it: the grip (where the weapon meets the subject) is the pivot it swings around — see the \"Weapon pivot\" output.\n"
          "3. Outputs: the background with the subject filled in, the subject RGBA, the weapon RGBA and the foe RGBA. The weapon is subtracted from the subject, so the subject image does not contain it.\n"
          "• The background fill uses OpenCV inpaint (fast but rough; it blurs detailed backgrounds). For a nicer background, repaint the filled image locally.\n"
          "• Requires opencv-python-headless.",
    "ja": "【被写体の切り抜き（アクションシーン）】本体・武器・相手をそれぞれ透過切り抜き（RGBA PNG）にし、抜けた場所を背景で埋めます。AVG アクションシーンの「被写体モーション」用：背景は動かさず、キャラ／武器／相手だけを動かしたりポーズを切り替えたりします。\n"
          "1. 画像を ComfyUI/input にコピーし「完成画像」で選びます。本体は Manga-Screentone の人物マスクで自動検出します（モデルは初回に自動ダウンロード）。メカなど人物以外は手塗りマスクに差し替えてください。\n"
          "2. 武器（刀剣・銃）と相手は手塗りです。「武器」「相手」マスクの LoadImage のミュートを解除（Ctrl+M）し、右クリック → Open in MaskEditor で塗って Save、対応する保存ノードのミュートも解除します。武器は握っている手まで塗ってください。グリップ（武器と本体の接点）が振る際の回転軸になります。位置は「武器の回転軸」出力で確認できます。\n"
          "3. 出力：被写体を埋めた背景、本体 RGBA、武器 RGBA、相手 RGBA。武器は本体から差し引かれるので、本体の画像には含まれません。\n"
          "• 背景の埋め込みは OpenCV inpaint（速いが粗く、細かい背景ではぼけます）。きれいにしたい場合は埋めた画像を部分的に描き直してください。\n"
          "• opencv-python-headless が必要です。",
}
