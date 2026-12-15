# 目标矿物和观测方式

刚启动时就能在 **原图与标尺** 预选目标和观测方式。第一次导入照片时，只有新建工程会带入预选值。打开已有工程会恢复保存的记录，包括留空的字段。

1. 点击空白矿物框或下箭头展开列表。输入“辉石”可缩小范围，点 **×** 清空名称。
2. 点击行末 **ⓘ** 查看这一项的镜下特征和复核建议。点 **返回列表** 回到原来的行。也可以用方向键定位后按 **F1**。
3. 点击名称或按 **Enter** 选用。收起列表时隐藏 **ⓘ**，需要查阅时再展开列表。

观测方式和右侧 **设置类别** 的下拉列表同样支持逐行查阅。查阅说明不会改动工程。自定义名称没有内置的矿物资料，点击图标会显示填写建议。

## 从多选到分类

点矿物框旁的 **多选**，勾选常用矿物，也可添加自定义元素或相名。多个名称以“、”分隔。例如选斜长石和普通辉石后，点 **按矿物取样分割**。先把“下一样点”设为斜长石，点击有代表性的点。再切换到普通辉石，继续取样。每行“归属矿物”可以单独调整。

软件先按灰度容差和最近样点分配像素，再按归属合并同一矿物的样点，分别提取连通区域。两类像素互相接触时也分别生成颗粒。相同灰度无法仅凭明暗区分，需结合其他资料检查。**按明暗或颜色分割** 也可指定一类候选。**按明暗自动分割** 仍只生成亮暗候选。

用 **设置类别** 修订归属。结果页点 **只选目标矿物** 会勾选名称与目标相同的类别，再点 **按当前选择重算**。需要各矿物单独的 CSD 时，每次只选择一种。更改目标列表不会重写已经复核的类别。

## 读图时怎样使用说明

- **双晶还是两颗晶体？** 选斜长石查看说明，先找板条外缘，再沿明暗条带追踪。检查不同转角下的消光以及单偏光中的接触边界。[斜长石薄片图例](https://sites.und.edu/dexter.perkins/opticalmin/plagioclase.htm)
- **裂隙是否切断了原晶形？** 橄榄石和蛇纹石的说明提醒你区分原晶形、残留矿物与交代产物。先确定要测量的对象，再给同批样品应用一致的边界规则。[橄榄石](https://sites.und.edu/dexter.perkins/opticalmin/olivine.htm) · [蛇纹石](https://sites.und.edu/dexter.perkins/opticalmin/serpentine.htm)
- **黑色区域是孔隙还是矿物？** 对照单偏光和反射光资料。只有单张透射光图时，可以先标记待跟进，再决定是否纳入。[透光性和光学特征](https://sites.und.edu/dexter.perkins/opticalmin/index.htm)
- **同一颗粒有几种灰度？** 背散射图中成分、表面起伏和取向都能影响衬度。检查不同灰度区是否共享外缘，需要定相时再结合元素分析。[JEOL 背散射像说明](https://www.jeol.com/words/semterms/20190129.113542.php)

## 资料范围

程序内置 32 个矿物或矿物组条目，说明文字可离线使用。以下资料便于进一步查阅。预设含有不同分类层级，例如普通辉石属于单斜辉石。在需要互斥的粒度统计中，请避免按上位类和下位类重复计入同一颗粒。

| 类别 | 可查阅的条目 | 参考资料 |
| --- | --- | --- |
| 长石与石英 | 斜长石、钾长石、碱性长石、石英 | [钾长石](https://sites.und.edu/dexter.perkins/opticalmin/kspar.htm) · [石英](https://sites.und.edu/dexter.perkins/opticalmin/quartz.htm) |
| 辉石、角闪石和橄榄石 | 单斜辉石、斜方辉石、普通辉石、透辉石、角闪石、普通角闪石、橄榄石 | [钙质单斜辉石](https://sites.und.edu/dexter.perkins/opticalmin/cpx.htm) · [斜方辉石](https://sites.und.edu/dexter.perkins/opticalmin/opx.htm) · [角闪石](https://sites.und.edu/dexter.perkins/opticalmin/hornblende.htm) |
| 片状矿物及蚀变产物 | 黑云母、白云母、绿泥石、蛇纹石、绿帘石 | [虚拟显微镜矿物手册](https://www.virtualmicroscope.org/teaching-resources/manual-of-minerals/minerals) · [绿帘石](https://sites.und.edu/dexter.perkins/opticalmin/epidote.htm) |
| 似长石、碳酸盐与其他常见矿物 | 霞石、白榴石、方解石、白云石、石榴子石、尖晶石 | [似长石](https://geologyistheway.com/minerals/feldspathoids/) · [碳酸盐](https://sites.und.edu/dexter.perkins/opticalmin/calcite.htm) · [石榴子石](https://sites.und.edu/dexter.perkins/opticalmin/garnet.htm) · [尖晶石](https://sites.und.edu/dexter.perkins/opticalmin/spinel.htm) |
| 常见副矿物 | 磷灰石、锆石、榍石、金红石、独居石 | [氟磷灰石](https://www.handbookofmineralogy.org/pdfs/fluorapatite.pdf) · [锆石](https://www.handbookofmineralogy.org/pdfs/zircon.pdf) · [榍石](https://sites.und.edu/dexter.perkins/opticalmin/sphene.htm) · [金红石](https://sites.und.edu/dexter.perkins/opticalmin/rutile.htm) · [独居石](https://handbookofmineralogy.org/pdfs/monazite-Ce.pdf) |
| 常见矿石矿物 | 磁铁矿、钛铁矿、赤铁矿、黄铁矿、铬铁矿 | [磁铁矿](https://www.handbookofmineralogy.org/pdfs/magnetite.pdf) · [钛铁矿](https://www.handbookofmineralogy.org/pdfs/ilmenite.pdf) · [赤铁矿](https://www.handbookofmineralogy.org/pdfs/hematite.pdf) · [黄铁矿](https://www.handbookofmineralogy.org/pdfs/pyrite.pdf) · [铬铁矿](https://www.handbookofmineralogy.org/pdfs/chromite.pdf) |

观测方式包含单偏光、正交偏光、反射光、背散射电子，以及“观测方式未注明”和“其他”。已知使用列表外的成像方法时选“其他”，没有拍摄记录时可先保留未注明。观测方式用于记录采集条件。矿物归属需要结合样点和其他观察复核。
