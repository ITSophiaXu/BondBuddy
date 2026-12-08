"""Versioned rules shared by ruler extraction and update scoring."""

SCORER_VERSION = "eval-update-scorer-12-dev"
SECTION_THRESHOLD = 0.60
PARAGRAPH_THRESHOLD = 0.60
MIN_SENTENCE_CHARS = 8
TABLE_THRESHOLD = 0.80
FREEZE_ALIGNMENT_FLOOR = 0.90
LENGTH_TOLERANCE_TWIP = 20
TABLE_WIDTH_PERCENT = 1
COLUMN_SHARE_POINTS = 2
SIZE_FLOOR = 0.70
PAGE_RULE_MIN_SOURCE = 50
PAGE_RULE_MIN_LOSS = 20

FONT_ALIASES = {
    name.casefold(): canonical
    for canonical, names in (
        ("SimSun", ("宋体", "SimSun")),
        ("SimHei", ("黑体", "SimHei")),
        ("FangSong", ("仿宋", "FangSong", "仿宋_GB2312")),
        ("KaiTi", ("楷体", "KaiTi", "楷体_GB2312")),
        ("Microsoft YaHei", ("微软雅黑", "Microsoft YaHei")),
    )
    for name in names
}
UNIT_LABELS = {"元": "CNY", "万元": "CNY_10K", "亿元": "CNY_100M", "%": "PERCENT", "倍": "TIMES"}
CURRENCY_SCALE = {"CNY": 0, "CNY_10K": 4, "CNY_100M": 8}
CELL_ZERO_SYMBOLS = frozenset({"零", "-", "—", "－"})
PENDING_MARKERS = {"szse_private": "【X】", "ppn": "【X】", "other": "【待人工确认】"}
FORBIDDEN_MARKERS = {"szse_private": ("【待补充】", "【待确认】", "【待人工确认】")}
DIMENSIONS = ("number", "text", "structure", "format")
STATES = ("retained", "changed_ok", "changed_wrong", "missed", "marked_pending", "extra_change",
          "extra_addition", "covered", "not_covered", "ignored")
