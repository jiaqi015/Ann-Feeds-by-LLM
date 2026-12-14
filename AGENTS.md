# Ann Feeds by LLM

发布默认同时交付京东 F1 和 GitHub 仓库。每次使用根目录 `bash deploy-to-f1.sh`，先验收京东，再推送同一提交到 GitHub main 和对应版本标签。核对两侧回执和 GitHub Actions。不要把其中一侧的成功当成双发布完成。

常规代码更新沿用线上动态库。只有明确交付新动态库时才传已验收的快照路径。GitHub 当前公开，提交前检查公开范围。GitHub 同步源码、开发样例和版本标签，排除服务器配置、密钥、DSH 私有目录、用户状态、日志与生产快照。禁止强推或覆盖他人修改。

提交前检查变更，前端文件修改后运行 `python3 frontend/build_frontend.py`，再执行 `bash run-tests.sh`。有待完成的回执时先核对京东版本。已切换用 `bash deploy-to-f1.sh --resume` 补发，仍是原版本用 `bash deploy-to-f1.sh --abort` 归档后按原参数重新发布。
