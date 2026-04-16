import time
import pandas as pd
import ccxt
import requests
from datetime import datetime, timedelta

# ================== 1. 核心实战配置 ==================
SYMBOL = 'ETH/USDT'           # 锁定ETH，波动率更高，更适合影线策略
STAGES = [5, 10, 25, 60]      # 马丁阶梯：5U -> 10U -> 25U -> 60U (认亏100U断尾)
INITIAL_BALANCE = 1000.0      # 模拟初始本金
WX_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=e213e35b-e095-4101-bc3f-75cdb8063bf5"

# 代理配置 (请确保你的梯子端口是 10808)
PROXIES = {
    'http': 'http://127.0.0.1:10808',
    'https': 'http://127.0.0.1:10808'
}

# ================== 2. 系统功能模块 ==================
def send_wx_msg(content):
    """企业微信实时报喜/报损"""
    headers = {"Content-Type": "application/json"}
    data = {"msgtype": "markdown", "markdown": {"content": content}}
    try:
        requests.post(WX_URL, json=data, timeout=5)
    except Exception as e:
        print(f"\n[微信通知失败]: {e}")

class GoldenTigerFinal:
    def __init__(self):
        self.balance = INITIAL_BALANCE
        self.current_stage = 0
        self.next_side = None      # 核心逻辑：记录下一单必须做的方向
        self.active_trade = None
        self.exchange = ccxt.binance({'proxies': PROXIES, 'timeout': 30000})

    def fetch_indicators(self):
        """抓取K线并精准计算布林带、RSI、带宽"""
        bars = self.exchange.fetch_ohlcv(SYMBOL, timeframe='15m', limit=100)
        df = pd.DataFrame(bars, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        
        # 计算布林带
        df['ma'] = df['close'].rolling(20).mean()
        df['std'] = df['close'].rolling(20).std()
        df['upper'] = df['ma'] + (df['std'] * 2)
        df['lower'] = df['ma'] - (df['std'] * 2)
        
        # 计算RSI (14周期)
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        df['rsi'] = 100 - (100 / (1 + (gain / loss)))
        
        # 波动率计算
        df['bandwidth'] = (df['upper'] - df['lower']) / df['ma']
        return df

    def get_signal(self, df):
        """
        金虎4.0核心：收线确认逻辑
        不在价格碰轨时进场，而是在15分钟收盘确定“缩脚”后再进场，极大提高30分钟胜率
        """
        last = df.iloc[-1]
        avg_bw = df['bandwidth'].rolling(24).mean().iloc[-1]
        
        # 1. 波动率熔断：如果带宽突然翻倍，说明是单边暴走，金虎休眠
        if last['bandwidth'] > avg_bw * 2.0:
            return None, "⚠️ 波动剧烈(带宽熔断)，休眠防踩雷"

        # 2. 极点影线确认
        # 做空信号：收盘在上轨附近 + 留有上影线（最高价比收盘价和开盘价都高明显）
        is_short_pin = last['close'] >= last['upper'] * 0.998 and (last['high'] - max(last['open'], last['close'])) > abs(last['open'] - last['close'])
        # 做多信号：收盘在下轨附近 + 留有下影线
        is_long_pin = last['close'] <= last['lower'] * 1.002 and (min(last['open'], last['close']) - last['low']) > abs(last['open'] - last['close'])

        # 校验换向马丁逻辑
        if (self.next_side is None or self.next_side == "SHORT") and is_short_pin and last['rsi'] > 75:
            return "SHORT", "🐯 发现ETH高位缩脚，准备空"
        if (self.next_side is None or self.next_side == "LONG") and is_long_pin and last['rsi'] < 25:
            return "LONG", "🐯 发现ETH低位支撑，准备多"
            
        return None, "🔎 扫描中...ETH目前在中轴徘徊"

    def run(self):
        start_txt = f"### 🐯 金虎 4.0 旗舰版启动\n> **目标品种**：{SYMBOL}\n> **初始本金**：{self.balance}U\n> **风控策略**：4阶硬损+多空换向"
        print(start_txt)
        send_wx_msg(start_txt)

        while True:
            try:
                df = self.fetch_indicators()
                curr_price = df.iloc[-1]['close']

                # --- 模块1：生死局自动结算 ---
                if self.active_trade and datetime.now() >= self.active_trade['settle_time']:
                    trade = self.active_trade
                    win = (trade['side'] == 'LONG' and curr_price > trade['price']) or \
                          (trade['side'] == 'SHORT' and curr_price < trade['price'])
                    
                    bet = trade['bet']
                    if win:
                        self.balance += bet
                        self.current_stage = 0
                        self.next_side = None
                        status = "✅ 盈利收割"
                    else:
                        self.balance -= bet
                        self.current_stage += 1
                        # 核心翻倍逻辑：输了换方向
                        self.next_side = "SHORT" if trade['side'] == "LONG" else "LONG"
                        status = "❌ 遗憾亏损"
                    
                    report = f"### 🔔 30分钟生死局结算\n**结果**：{status}\n**方向**：{trade['side']}\n**下注**：{bet}U\n**当前余额**：{round(self.balance, 2)}U"
                    
                    # 检查是否触发100U硬止损
                    if self.current_stage >= len(STAGES):
                        report += "\n\n🚨 **警告**：触发第4阶硬损！本轮认赔重置，保住本金！"
                        self.current_stage = 0
                        self.next_side = None
                    
                    print(report)
                    send_wx_msg(report)
                    self.active_trade = None

                # --- 模块2：极点捕捉开仓 ---
                if not self.active_trade:
                    signal, desc = self.get_signal(df)
                    if signal:
                        bet = STAGES[self.current_stage]
                        self.active_trade = {
                            'side': signal, 'price': curr_price, 'bet': bet,
                            'settle_time': datetime.now() + timedelta(minutes=30)
                        }
                        msg = f"### 🚀 金虎出击({SYMBOL})\n**方向**：{signal}\n**阶梯**：第{self.current_stage+1}阶\n**注码**：{bet}U\n**价格**：{curr_price}"
                        print(msg)
                        send_wx_msg(msg)
                    else:
                        print(f"\r[{datetime.now().strftime('%H:%M:%S')}] {desc}", end="")

                time.sleep(30) # 30秒扫一次，既不卡顿也不延迟
            except Exception as e:
                print(f"\n[系统提醒]: 正在重新连接币安服务器... {e}")
                time.sleep(10)

if __name__ == "__main__":
    bot = GoldenTigerFinal()
    bot.run()