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

1. 每台电脑使用独立的 instance 目录。在工作台目录运行 `node relay/enroll.mjs`。它只输出设备登记摘要，私有配置保存在本机。不要把另一台电脑的设备文件或钱包复制过来。保护该文件，丢失后不能凭电脑名称取回绑定。
2. 管理员将摘要追加至服务器 /etc/gtt-capture/config.json 的 devices 数组。保留原 devices、merchants、database 和 listen。merchants 以编号名称为键，每项有 operator、secret，配置仅供独立服务读取。不得将文件提交至仓库、聊天或命令历史。数据库位于 /var/lib/gtt-capture/routes.sqlite，部署更新时保留。每个中继只启动一个实例。
3. 重新加载独立中继后，核对 /health、设备接入和原工作台回执。保存本机旧窗并核对未结回合，才将 instance/gtt-relay.pending.private.json 改名为 gtt-relay.private.json，按登记实例重启工作台并刷新。旧普通和演示配置保留。退出固定模式时先结清并保存，再恢复文件名和旧回调配置。离线不会释放编号。
4. 第一次自动分配空闲普通编号。没有空闲普通编号就等待，演示需要手动选择。顶部商户框显示本机、占用、可选、未配置。保存窗口后手动切换，目标冲突时原绑定不变。其他电脑离线也不会释放绑定。设备进程重启后旧连接占用最多保留约 35 秒。断线后自动退避重连，最长约 30 秒。旧回执按原归属处理，原电脑不可达时报错，不能转交新电脑。
5. 单独检查签发、真实入场、余额和同一局回执。健康检查通过只证明网络入口可达。超时或回执不明时保留原单核对，禁止重复下注。旧商户与编号商户分别存账，转换时按原窗核对。

## 部署记录

固定入口已通过公网检查。2026-12-04 UTC 01:24:06 仅更新中继，PID 985143。设备轮询在 01:24:06.571 发现断线，01:24:07.536 自动恢复。此记录只验证传输通道。15 个新商户已在 TES 创建并逐个回读。设备正式启用前仍须配置新商户凭据、检查真实签发与原窗结算。

2026-12-04 由本次工作台改造通过 AWS 托管命令部署至 GTT_GAME，独立工作目录 /opt/gtt-capture，启动命令见 gtt-capture.service。首次启动 PID 983984，UTC 00:51:59，监听 172.31.34.87:19120。后续操作须重新核对 systemd 主进程、启动时间和监听归属。仅新增安全组规则 sgr-03355e7a3c0f0d43b、sgr-0ba77c4870e00e295 和主机上带 gtt-capture 注释的两条内网规则。不要重启 GTT 业务服务或放开公网直连。撤回时先保全账本与在途回调，按独立资源标识核对后操作。
