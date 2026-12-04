# TES 固定出口和回调

## 运行范围

GTT 上的独立服务 gtt-capture 只向 TES 的 gameUrl 接口签发，使用 IPv4。三种钱包回调通过工作台主动建立的 HTTPS 长轮询交给本机钱包。中继只持久化设备绑定、短期进程占用、会话与玩家标识的摘要及归属。游戏脚本、图片、音频和 Spin 原包仍按工作台原有逻辑在本机去重。

固定域名为 `capture.gttgames.com`。Cloudflare 只处理 DNS。独立 CloudFront 分配 E1CDNGQOOCKO8I 强制 HTTPS、禁用缓存，保留 Host 和 Authorization。原 ALB 只增加优先级 35 的精确域名规则。专用目标组 gtt-capture 仅访问 GTT 内网 19120，健康检查为 GET /health。请将这些独立资源纳入基础设施变更核对，防止重建实例或负载均衡时丢失配置。

普通编号 sds_fp_normal_01 至 10，演示编号 sds_fp_demo_01 至 05。新建时选择正确模式。国家美国，语言 en，普通 RTP 9，最高派彩倍数 9000，PreBetDecision 留空。三条回调在固定域名下分别为
- /api/v1/callbacks/fp/verifySession
- /api/v1/callbacks/fp/cashGet
- /api/v1/callbacks/fp/cashTransferInOut

本次从实例访问 TES 实测 IPv4 为 184.195.10.174。若迁移实例，先迁移固定地址并复测。CloudFront 地址不用于 TES 签发白名单。

## 增加一台电脑

1. 安装 Node 24.17+、Python 3.12，首次运行工作台启动脚本。设备身份自动生成在本机 instance 目录，再次启动沿用同一身份。设备未登记时，在厂商连接详情或运行 node relay/enroll.mjs 查看摘要。
2. 中继管理员将本机摘要追加到 /etc/gtt-capture/config.json 的 devices 数组，保留其他配置，按运维流程重新加载中继。首次启动的客户端会自动重试。
3. 服务器为已登记设备分配空闲普通编号，也可手动选择可用编号。逐项核对设备在线、商户绑定、真实签发与对应的钱包回调。
## 部署记录

固定入口已通过公网检查。2026-12-04 UTC 01:24:06 仅更新中继，PID 985143。设备轮询在 01:24:06.571 发现断线，01:24:07.536 自动恢复。此记录只验证传输通道。15 个新商户已在 TES 创建并逐个回读。设备正式启用前仍须配置新商户凭据、检查真实签发与原窗结算。

2026-12-04 由本次工作台改造通过 AWS 托管命令部署至 GTT_GAME，独立工作目录 /opt/gtt-capture，启动命令见 gtt-capture.service。首次启动 PID 983984，UTC 00:51:59，监听 172.31.34.87:19120。后续操作须重新核对 systemd 主进程、启动时间和监听归属。仅新增安全组规则 sgr-03355e7a3c0f0d43b、sgr-0ba77c4870e00e295 和主机上带 gtt-capture 注释的两条内网规则。不要重启 GTT 业务服务或放开公网直连。撤回时先保全账本与在途回调，按独立资源标识核对后操作。
