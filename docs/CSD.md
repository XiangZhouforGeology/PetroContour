# 自动晶体粒度分布

原图与工程走 [分割、复核和重算流程](WORKFLOW.md)。独立测量表、掩膜及 .csd 可在 **分析 → 独立文件分析** 中填写标尺、分析区或面积，再运行计算。命令行读取工程时沿用保存的纳入范围、晶形与分档，显式计算参数优先。

## 输入约定

| 输入 | 必需条件 | 处理方式 |
| --- | --- | --- |
| 原始岩相图 | 物理像素间距和有效区。填写标尺，或从已有 ROI JSON 读取 `scale_mm_per_pixel` | 按亮、暗或暖色对比度在原尺寸分割，按四邻域形成候选颗粒。可设置像素面积上下限与中值滤波 |
| 二值或标签掩膜 | 物理像素间距和匹配尺寸的有效区掩膜、全图选择或已知有效面积 | 二值按连通域，标签按整数 ID 计数。二值可选择黑色前景。提供实际面积而无空间 ROI 时，只能判断图像边界 |
| 逐粒测量 | 长轴、短轴、长度单位和有效面积 | 支持 ImageJ `Major`/`Minor` 和 PetroContour `major_mm`/`minor_mm` 列。面积可随测量数据携带，或由用户设置 |
| 已有项目或 .csd | PetroContour 项目保留原图关联、校准和有效区。旧 CSDCorrections 文件须含逐粒数据 | 仍可使用其中保存的测量。旧文件有两组原始数据时选择其中一组 |

原图的 ROI JSON 接受 `points` 和可选的 `holes`。带外层 `roi` 的记录可附原图宽、高、SHA-256 校验值与标尺。运行前核对已有 ROI 或掩膜对应的原图，以及有效面积的单位。光学条件、目标矿物和分析区域应在研究数据中一并记录。

命令行可保存参数并复跑同一批设置。ImageJ 例子使用已校准的毫米长短轴和 381.7927 mm² 的有效面积。

```powershell
.\.venv\Scripts\python.exe run_petrocontour.py csd "imagej.csv" --unit mm --area 381.7927 --area-unit mm2 --output "CSD结果"
.\.venv\Scripts\python.exe run_petrocontour.py csd "image Panorama.jpg" --roi "PL29-ROI.json" --segmentation warm --threshold 45 --min-area-px 75 --median 3 --output "PL29-原图"
```

需要跨样品比较时，可用 `--edges` 指定共同的毫米分档边界，用 `--shape` 指定同一组三轴比。默认每十倍尺寸分四档，按入档截面短轴与长轴之比估算一个固定晶形，也可指定球形或短轴:中轴:长轴。若最大尺寸可能来自末档以外的晶体，调整上限做敏感性复算。只有正的校正密度能取对数，零值造成的断点会保留在曲线上。

## 输出口径

| 文件 | 内容 |
| --- | --- |
| `csd_table.csv` | 分档上下界与中点、二维截面计数、校正后的体积计数密度和粒径密度、自然对数、计数自举区间、反算计数与分档状态 |
| `csd_curve.svg` | 估计的晶体长轴直径（mm）与粒径密度 ln（mm⁻⁴）。有足够连续有效分档时附拟合线 |
| `csd_metadata.json` | 输入校验值、面积、软件版本、晶形、分档、拟合范围、反算偏差和限制 |
| `observed_grains.csv` | 进入 CSD 工作流的二维长短轴与可用面积 |
| `segmentation_preview.jpg` | 原图入口的缩略轮廓叠加 |

当前方法假设薄片可视为零厚度平面，晶体为同轴比、随机取向的椭球。根据方向交切概率和截面缩小效应构建分档矩阵，从大到小反算晶体粒径分布。分档内真实长轴按均匀分布处理，末档边界限定反演范围。报告的自举区间只描述固定晶形与参数下的计数扰动，观测计数为零的档留空。晶形、分割、样品间变化和分布尾部的误差需要单独评估。 [Wicksell 的平面截面模型](https://doi.org/10.2307/2332027)

附件里的 CSDCorrections 使用自己的晶形、圆度和组构校正。PetroContour 的独立椭球模型与其数值一致性仍需逐档对照。PL29 论文表 2 可核对二维颗粒数和区域统计。三维 CSD 则需要同组逐粒测量、分档和校正参数对应的曲线基准。 [Higgins 的 CSDCorrections 方法](https://mdhiggins.ca/csdcorrections.html) · [PL29 论文](https://doi.org/10.13745/j.esf.sf.2020.5.34)
