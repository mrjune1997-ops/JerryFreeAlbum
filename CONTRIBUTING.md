# 参与贡献

感谢愿意改进这个项目。它是给具体业务流程用的工具，所以「改得对」比「改得多」重要。

## 动手之前

1. 先搜 Issue，确认没有相同问题或需求；
2. 涉及行为变更的改动，先开 Issue 说明场景，避免做完才发现方向不对；
3. 提 PR 请基于 `main` 新建分支，命名用 `feat/xxx`、`fix/xxx`、`docs/xxx`。

## 本地验证

提交前请自己跑通对应端的检查，PR 里写明结果：

```bash
# 桌面端：服务端测试
cd windows
python -m pytest server -q

# 桌面端：前端脚本语法检查
python desktop/tools/check_js.py

# Android：单元测试
cd android
gradlew.bat testDebugUnitTest
```

## 代码约定

- **桌面端**：Python 3.11+，`server/` 下每个模块职责单一；新增接口要同时写测试。
- **前端**：`windows/prototype/` 是原生 JS 单页，没有构建步骤，改动后直接刷新即可。
- **Android**：Kotlin + Compose，`app/src/main/java/com/jerry/freealbum/` 按 `core` / `data` / `ui` 分层。
- 注释写「为什么这样做」，不写「这一行做了什么」。
- 不要提交任何用户数据、`album.db`、图片目录、密钥或 keystore。

## 双端接口契约

桌面端与 Android 端是独立版本号，但**接口契约必须对齐**：
改动 `windows/server/mobile_api.py` 的路由或响应字段，需要同步检查
`android/app/src/main/java/com/jerry/freealbum/data/` 的解析与能力协商逻辑，
否则手机端会出现「扫上了但型号是空的」这类静默失配。

## 提交信息

采用 `<type>: <简短说明>` 的形式，例如：

```
fix(desktop): 汇率缺失时不再把金额写成 0
feat(android): 支持从截图识别配对二维码
docs: 补充 PI 导出语种说明
```

## 许可

本项目**仅限非商业使用**（[PolyForm Noncommercial 1.0.0 + 附加条款](LICENSE)）。
提交代码即表示你同意：你的贡献以同一许可授权给本项目，且不包含从别处拷来的、许可不兼容的代码。

如果你的贡献涉及第三方代码或素材，请在 PR 中注明来源与许可证。
商业使用需另行取得[付费买断授权](COMMERCIAL-USE.md)。
