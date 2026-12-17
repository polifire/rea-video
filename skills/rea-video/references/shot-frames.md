# Offline shot prompts · 离线逐镜头工作流

优先复用已有材料。根据用户目标选最短路径，默认不联网、不启动模型、不生成网页或调用生成平台。以下命令在安装好本分支的环境中执行，详见 [环境设置](setup.md)。

## 已有报告

- 仅导出时运行 `rea-video shot-export "工作目录/shots.json" -o "成品" --notes`。保留工作报告和原图。成品包不依赖原视频、FFmpeg 或本地模型。缺少必要原图时说明缺失的镜头及文件。
- 已有分析且只改文案时，编辑工作副本的 `descriptions.json`，运行 `rea-video shot-prompts "工作目录/shots.json" --notes`。会原地刷新 JSON 和同名 Markdown。仅有报告也可运行，笔记只使用测量数据。
- 五项描述为 `subject`、`scene`、`action`、`material`、`style`。保留 `id`、`start_frame`、`end_frame`。人工修改优先，模型只补空项。`text_override` 为 null 时使用入选 OCR，空字符串抑制自动文字，非空字符串替换自动文字。
- 若要在单独的只读描述文件中指定内容，使用 `--descriptions FILE`。未启用模型时只采用该文件列出的内容。启用自动补全时先采用其非空覆盖，再保留默认文件的非空值，最后才补缺失项。

## 从本地视频开始

```sh
rea-video doctor --base
rea-video shot-frames "ref.mp4" -o out/auto
rea-video shot-frames "ref.mp4" --ranges "ranges.json" -o out/manual
rea-video shot-export out/auto/shots.json --notes
```

`--ranges` 使用按秒排序、不重叠的数组，例如 `[{"start":0,"end":1},{"start":1,"end":2}]`。区间包含起点，排除终点。核对首中尾实际显示时间，尤其注意渐变转场、动画和快速形变。

多条视频可用 `rea-video shot-batch "a.mp4" "b.mp4" -o out/batch --notes`，也可用 `rea-video shot-batch --manifest tasks.json -o out/batch`。清单示例为 `[{"video":"a.mp4"},{"video":"b.mp4","ranges":"ranges.json","out":"manual"}]`。输入路径相对清单，`out` 相对批量根目录。检查 `batch-summary.md`，区分各任务的成功、失败与耗时。

## 用户明确选择增强时

`--auto-describe` 使用 Ollama 本机的 `qwen3-vl:4b-instruct`。`--enhance` 包含自动描述，先执行 PaddleOCR、SAM 2 分割和单主体跟踪。可用于 `shot-frames`、`shot-prompts` 和 `shot-batch`。运行 `rea-video doctor --enhance`，缺少组件时提供本机修复提示。增强刷新只有关键帧时会降低采样密度。模型失败后保留旧报告。

## 交付检查

1. 用 `shots.md` 对照切点、帧、蒙版和轨迹。`tracking.separation` 为 `subject`、`camera`、`both` 或 `static` 时按测量说明运动。遇到 `partial`、`unknown`、`no_seed`、`uniform` 或无跟踪数据时，提示无法可靠分离。面积变化可能来自物体形变。
2. 检查 `prompts.json` 中的 `description_sources`、`field_is_auto_draft` 和 `warnings`。模型内容是草稿，OCR 只能定位到采样图。多主体、遮挡、轨迹丢失都需人工复核。
3. 交付 `prompts.md`、`prompts.json`、各 `shot_XXX/` 文件夹和可选笔记。优先推荐首帧配图生视频提示词。文生视频需要足够的语义描述。不要承诺真实生成模型能精确还原。
