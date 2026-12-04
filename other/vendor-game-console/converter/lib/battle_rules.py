"""从同版规则和建模样本构造对战参数，只保留可复核的玩法字段。"""
from decimal import Decimal
from ways_engine import RuleGap

def configure(model,wording,training,report):
    required=('reaches 18','reset to 9','3 rounds of Rock Paper Scissors','5 free spins',
              '3 to 8 Wild','5 frames','Wolf, Claws','Wild, Hood, Basket','each Bet Amount')
    if not all(x.lower() in wording.lower() for x in required):
        raise RuleGap('这版对战与已支持的奖励条件不同，请核对原版规则后适配。')
    offers=[]
    for step in training:
        for item in ((step.get('sf') or {}).get('ss') or {}).values():
            ratio=Decimal(str(item['cp']))*100/Decimal(str(step['tb']))
            if ratio!=int(ratio) or ratio<=0:
                raise RuleGap('小游戏报价与投注比例需要适配。')
            offers.append(int(ratio))
    columns=[[s['rl'][i:i+3] for s in training] for i in range(0,15,3)]
    free=[[col for col in pool if all(v==0 or 2<=v<=11 for v in col)] for pool in columns]
    model['duel']=dict(gesture=1,offers=offers,columns=columns,featureColumns=free)
    model['local_weights']='普通盘面按同版各轴抽样。小游戏按已见报价抽样。手势、框和替换数量用本地随机模型，免费轴使用未含力量与手势的普通轴样本。原厂分布未知。'
    report['battle_basis']=dict(offer_percent=sorted(set(offers)),local_model=model['local_weights'],
        rules='力量达到 18 后出拳三次，每胜一次得 5 次免费旋转。小红帽用 5 框，狼用 1 框。',
        protocol='同版客户端 SpinType、BonusGestures、BonusGameResult、SlotProperties 和奖励模型。缺少原包的结算分支单列为本地推导。')


def evidence(fixture,si,previous,actions):
    fields=('st','nst','rl','orl','sf','bf','bns','tb','tw','aw','ctw','wp','rwsp','lw','fstc','ge')
    fixture['sf']=si.get('sf')
    fixture['_battle']=dict(bf=si['bf'],bns=si.get('bns'),ge=si.get('ge'),
        previous=previous['bf']['sc'] if previous else None,
        actions=[dict(row=i,route=route,choice=int(choice) if choice else None,
                      expected={k:s.get(k) for k in fields}) for i,route,choice,s in actions])
