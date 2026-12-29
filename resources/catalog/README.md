# 内置技能、白因子与支援卡目录

本目录保存由公开页面抓取并规范化的基础目录，随源码、运行时包和安装包分发：

```text
技能：1031 条       来源 U-tools /skills
支援卡：427 条      来源 U-tools /supports/rankings/friendship
育成马娘：278 条    来源 U-tools /cards
白因子：606 条      来源 pure-db /ja-jp/search
  共通技能因子：473
  比赛因子：37
  剧情因子：35
  其他因子：61
```

- `base-catalog.json`：可由 `CatalogService` 直接导入的规范化目录包。
- `character-cards.json`：育成马娘本名、皮肤标题、角色卡编号与本地头像映射。
- 原始 HTML 快照与运行记录位于被 Git 忽略的 `data/catalog-bot`。
- 支援卡图片属于第三方游戏图像，不放入 Git；抓取器默认下载到 `data/catalog-assets/support-cards`。
- 育成马娘头像同样缓存到 `data/catalog-assets/character-cards`，由安装包构建脚本一并打包。

重新抓取：

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -X utf8 .\scripts\fetch_catalog_bot.py --version 2026.12.30.2
```

仅更新目录、不下载图片时添加 `--skip-images`。抓取器会检查 robots.txt、缓存页面、使用 ETag／Last-Modified、限频并支持图片断点续传。

更新育成马娘目录与头像：

```powershell
.\\.venv\\Scripts\\python.exe -X utf8 .\\scripts\\fetch_character_cards.py
```
