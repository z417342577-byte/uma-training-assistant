# 竖屏 UI 标定与素材包

赛马娘横屏模式使用右侧常驻菜单布局，横屏坐标不能复用于正常竖屏界面。助手设置中的“游戏画面模式”会传给任务快照、视口校验、页面导航和库存扫描；竖屏模式缺少对应素材包时，自动操作会安全暂停。

## 所需竖屏截图

至少准备以下原始游戏客户区截图，保存在被 Git 忽略的 `data/reference-captures/uma-portrait`：

1. 首页与右侧菜单展开状态。
2. 个人资料页。
3. 强化编成页。
4. 支援卡菜单页。
5. 支援卡一览页。
6. 支援卡详情页。
7. 持有物页与 `タフネス30` 所在行。
8. 显示设置排序／筛选页。
9. 之后接入的马娘卡、殿堂、技能、因子、比赛结算页面。

截图必须保留游戏客户区的真实宽高比例，不要手工裁掉标题栏以外的画面，不要缩放后重新截图。

## 布局配置

创建 `data/reference-captures/uma-portrait/layout.json`。每个 `box` 都使用相对当前模式的归一化坐标 `[x, y, width, height]`，范围 `0..1`。

```json
{
  "display_mode": "portrait",
  "templates": [
    {
      "name": "Menu.ProfileButton",
      "source": "portrait-home-menu.png",
      "box": [0.0, 0.0, 0.0, 0.0],
      "page": "home_menu",
      "description": "个人资料入口"
    }
  ],
  "points": {
    "home.menu_button": [0.0, 0.0],
    "home.bottom_button": [0.0, 0.0],
    "home.profile_button": [0.0, 0.0],
    "home.formation_entry": [0.0, 0.0],
    "training.support_button": [0.0, 0.0],
    "support_menu.list_button": [0.0, 0.0],
    "support_list.first_card": [0.0, 0.0],
    "support_list.back": [0.0, 0.0],
    "support_detail.next_arrow": [0.0, 0.0],
    "support_detail.close": [0.0, 0.0],
    "inventory.scroll": [0.0, 0.0]
  },
  "boxes": {
    "support_detail.crop": [0.0, 0.0, 0.0, 0.0],
    "support_detail.art": [0.0, 0.0, 0.0, 0.0]
  }
}
```

示例中的 `0` 只是字段格式占位，不会通过构建校验。实际标定时必须替换为截图中的真实坐标。

竖屏构建器强制要求以下模板：

- `Common.MenuTitle`
- `Menu.ProfileButton`
- `TrainingMenu.FormationEntry`
- `TrainingMenu.SupportCardsButton`
- `SupportMenu.ListButton`
- `SupportCardList.Title`
- `SupportCardDetail.Title`
- `SupportCardDetail.NextArrow`
- `SupportCardDetail.CloseButton`
- `Profile.Title`

缺少任一模板、点位或区域时，构建器会拒绝生成“已标定”的竖屏包。

## 构建命令

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -X utf8 .\scripts\build_uma_ui_pack.py --capture-dir data\reference-captures\uma-portrait --layout-config data\reference-captures\uma-portrait\layout.json --output-root data\shared\assets-pack --version 2026.12.30.1 --display-mode portrait
```

生成的竖屏包目录为 `data\shared\assets-pack\uma-ui-2026.12.30.1-portrait`。游戏衍生截图和裁剪模板仍仅保存在本地 `data`，不进入 GitHub。

## 切换与验证

1. 在“助手设置 → 游戏与账号 → 游戏画面模式”选择竖屏并保存。
2. 在设备连接页检测连接，确认实际视口宽高为竖屏。
3. 先运行离线页面回放，确认各页面 OCR、模板和点位结果。
4. 再从只读支援卡扫描开始实机验证；育成内操作需在对应页面模板补齐后再启用。
