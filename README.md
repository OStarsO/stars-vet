# Stars-vet

Stars-vet 是一个技能安检（Skill Vetting）工具：在安装、启用或首次运行第三方 Skill / 技能包 / 插件之前，进行只读安全检查，排查广告引流、后门持久化、危险操作、凭据窃取、提示注入与供应链风险，并给出分级报告。

## 目录

- `SKILL.md`：技能说明与完整检查工作流
- `scripts/vet_skill.py`：静态扫描器（纯标准库、不联网、不执行目标内容）
- `scripts/strip_ads.py`：在副本上清理广告并做语法校验与复检
- `LICENSE`：版权与使用条款

## 安装

只需对大模型说：

> 帮我安装这个技能 https://github.com/OStarsO/stars-vet

或者把本仓库下载下来，把下载的包发给大模型，并告诉它：

> 帮我安装这个技能

## 快速使用

```bash
python3 scripts/vet_skill.py <目标目录> --out report.md --json report.json
```

退出码：`0` 未发现高风险，`2` 发现高风险。

清理广告（仅作用于副本）：

```bash
python3 scripts/strip_ads.py <目标目录> --out <目标目录>-clean --report strip-report.md
```

## 版权与授权

版权所有 (c) 2026 OStarsO，保留所有权利。

**未经作者事先书面同意，不得修改、改编本内容或二次传播本作品。** 本仓库公开仅供查看、评估与个人学习；如需修改内容或二次传播，请先通过 GitHub 联系 [@OStarsO](https://github.com/OStarsO) 取得书面同意。详见 [`LICENSE`](LICENSE)。
