# 自制姿势参考（AI 生成，可审查许可）

原图库图片（ギア）不可商用。本流水线只用文字描述在本地生成姿势参考，再提取深度图，
结果以「自制参考・AI生成」体系出现在网页姿势库、合成台与 ComfyUI 选图器中。

```
data/custom/pose-specs.json ──generate──▶ img/custom/pose/*.png + thumbs/custom/pose/*.jpg
                              ──depth────▶ img/depth/custom/pose/*.webp + thumbs/depth/custom/pose/*.webp
                              ──build────▶ data/pose-custom-zh.json
每张图的模型 / 种子 / 提示词 / 哈希 ──▶ data/custom/pose-provenance.json
```

## 运行

需要本地 ComfyUI（默认 `http://127.0.0.1:8188`）和一个 SDXL 模型；用 ComfyUI 的虚拟环境执行：

```bash
PY=~/Projects/ComfyUI/.venv/bin/python
$PY scripts/custom_poses.py generate --ckpt RealVisXL_V5.0_fp16.safetensors --model-license UNVERIFIED
$PY scripts/custom_poses.py depth     # Depth Anything V2 Small（Apache-2.0），首次运行自动下载
$PY scripts/custom_poses.py build
```

- 新增姿势：在 `pose-specs.json` 的 `poses` 里加一条（`number`、`分类`、`姿势名称`、英文 `pose` 描述、`angles`），
  再给 `data/i18n/en|th/poses.json` 补 `custom_<number>` 的译名（`pnpm test` 会检查）。
- `--style human|mannequin`：提示词模板，单个姿势可用 `"style"` 字段覆盖。实测 SDXL 对「人体模型」理解偏向商场展示假人，
  手部动作和道具经常丢失；`human`（灰色紧身衣真人）的姿势还原度明显更好，深度图用途不受影响。
- 已有图片默认跳过；`--force --only C002,C005` 重新生成指定编号（会作废旧深度图）。
- 一个姿势的多个角度是分别生成的，**不保证是同一姿势的不同视角**；需要严格多视角一致时请改用 3D 人偶渲染。

## 许可审查清单

`许可` 字段来自 `--model-license`，审查前保持 `UNVERIFIED`。商用前确认：

1. 生成模型（checkpoint）的许可证是否允许商用输出，以及使用限制条款。RealVisXL V5.0 各处标注不一致（OpenRAIL++ / 非商用），需以作者官方页面为准；
   需要明确许可时可换用 SDXL Base 1.0（CreativeML OpenRAIL++-M）等。
2. 深度模型只用 Depth Anything V2 **Small**（Apache-2.0）；Base / Large 为 CC-BY-NC-4.0，不可替换。
3. `image_inputs` 为空，即生成时没有使用任何第三方图片作为输入。
4. 所在组织对 AI 生成物使用的内部规定。

## 搭配 ControlNet 使用

`docs/workflows/sdxl_depth_controlnet.api.json`：深度图 → xinsir ControlNet Union（Apache-2.0，`SetUnionControlNetType=depth`）→ SDXL。
节点 1 为深度图、节点 4 为正向提示词，可在 ComfyUI 中直接载入，也可在合成台「自定义工作流」导入。
深度图会同时锁定轮廓和体型；只想固定动作、改变体型或宽松服装时，降低 `strength`（0.5 左右）或 `end_percent`。
