"""工作台原版游戏提示和欢迎页识别。"""
import re
from pathlib import Path


_probe = Path(__file__).with_name('game-probe.js').read_text(encoding='utf-8')
_classic = Path(__file__).with_name('fp-classic-panels.js').read_text(encoding='utf-8')
PROBE = f'opts => ({_probe})(opts, ({_classic}))'
LABELS = {
    'speedOptions': ['Spin Options','旋转设置','旋轉設定'],
    'device': ['Continue to Game', '继续进入游戏', '繼續進入遊戲'],
    'welcome': ['Get started', 'Start game', 'Play game', 'Enter game', 'Tap to start', 'Click to start',
                'Start', 'Play', '开始游戏', '開始遊戲', '进入游戏', '進入遊戲', '点击开始', '點擊開始',
                '开始', '開始', 'Começar', 'Iniciar', 'Jogar', 'Empezar', 'Jugar', 'Bắt đầu', '시작', 'เริ่มเกม'],
    'menu': ['Menu', 'Game menu', 'Settings', 'Wallet', 'User profile', 'More', '菜单', '選單', '设置', '設定',
             '钱包', '錢包', 'Menú', 'Configurações', '설정', '메뉴', 'เมนู'],
    'sound': ['Sound', 'Sound on', 'Sound off', 'Audio', 'Mute', 'Unmute', '声音', '聲音', '音效',
              'Sonido', 'Som', 'Âm thanh', '사운드', 'เสียง'],
    'paytable': ['Paytable', 'Pay table', 'Payout table', '赔率表', '賠率表', '赔付表', '賠付表', '奖金表', '獎金表',
                 'Tabla de pagos', 'Tabela de pagamentos', 'Bảng trả thưởng', '지급표', 'ตารางการจ่าย'],
    'rules': ['Rules', 'Game rules', '游戏规则', '遊戲規則', '规则', '規則', 'Reglas', 'Reglas del juego', 'Regras',
              'Regras do jogo', 'Luật chơi', '게임 규칙', 'กติกาเกม'],
    'history': ['History', 'Game history', 'Bet history', '历史', '歷史', '历史记录', '歷史記錄', '歷史紀錄', '游戏历史', '遊戲歷史', '游戏记录', '遊戲紀錄',
                'Historial', 'Histórico', 'Histórico de jogos', 'Lịch sử', '기록', 'ประวัติ'],
    'close': ['Close', 'Dismiss', 'Back', '×', '✕', '关闭', '關閉', '返回', 'Cerrar', 'Volver', 'Fechar', 'Voltar',
              'Đóng', '닫기', 'ปิด'],
    'turbo': ['Turbo', 'Turbo spin', 'Quick spin', 'Fast spin', '极速', '極速', '加速', '快速旋转', '快速旋轉',
              'Giro turbo', 'Giro rápido', '터보', 'เทอร์โบ'],
    'spin': ['Spin', 'Spin the reels', '旋转', '旋轉', '转动', '轉動', 'Girar', 'Rodar', 'Quay', '스핀', 'หมุน'],
    'autoTitle': ['Auto Spin', 'Auto Spins', 'Autoplay', '自动旋转', '自動旋轉', 'Giro automático', 'Quay tự động',
                  '자동 회전', 'หมุนอัตโนมัติ'],
    'autoOpen': ['Auto Spin', 'Autoplay', '自动旋转', '自動旋轉', 'Giro automático', 'Quay tự động', '자동 회전', 'หมุนอัตโนมัติ'],
    'autoStop': ['Stop Auto Spin', 'Stop Autoplay', '停止自动旋转', '停止自動旋轉'],
    'autoCount': ['Number of Auto Spins', 'Number of Autospins', '自动旋转次数', '自動旋轉次數', 'Número de giros automáticos',
                  'Số lần quay tự động', '자동 회전 횟수', 'จำนวนการหมุนอัตโนมัติ'],
    'autoStart': ['Start', 'Start Auto Spin', '开始', '開始', '开始自动旋转', '開始自動旋轉', 'Iniciar', 'Comenzar', 'Bắt đầu', '시작', 'เริ่ม'],
}
def _notice_key(text):
    return re.sub(r'[\s.。,…，!！]+', '', text.casefold())


# 来自 PG 的 GameShell、ErrorLib、General 中英文语言包。
NOTICE_TEXT = {
    'network_busy': ('Network is busy, retrying now...', '网络繁忙，正在重试...'),
    'disconnected': ('Failed to connect to game server, please check your network connection or try again.',
                     '未能连接到服务器，请检查您的网络或重试。'),
    'session_expired': ('Session timeout, please login again.', '会话已超时，请重新登录。',
                        'Session timeout or the account has logged into another device. Please login again.',
                        '会话已超时或此账户已在其他设备登录，请重新登录。'),
    'authentication_failed': ('Authorization failed, please try again.', '未能成功登录认证, 请重试。'),
    'maintenance': ('We are undergoing maintenance, please try again later.', '正在进行维护，请稍后再试。'),
}
NOTICE_KEYS = {_notice_key(text): kind for kind, messages in NOTICE_TEXT.items() for text in messages}
NETWORK_TITLES = tuple(map(_notice_key, ('Network Error', '网络异常')))
NETWORK_DETAILS = tuple(map(_notice_key, ('Please check your internet connection', '请检查您的网络')))
NOTICE_KEYS.update({title + detail: 'disconnected' for title, detail in zip(NETWORK_TITLES, NETWORK_DETAILS)})
PROBE_ARGS = dict(labels=LABELS, notices=NOTICE_KEYS, networkTitles=NETWORK_TITLES, networkDetails=NETWORK_DETAILS)
