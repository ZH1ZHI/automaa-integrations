"""Exact public labels for commonly farmed items. Never learn labels from a report."""

# Compare against MAA's static item_index.json when updating this table.
# Item ID | Simplified Chinese | Traditional Chinese | English | Japanese | Korean
# Keep the ID for maintenance only. AutoMAA v1 provides names without item IDs.
_ITEMS = """\
2001|基础作战记录|基礎作戰記錄|Drill Battle Record|入門作戦記録|기초작전기록
2002|初级作战记录|初級作戰記錄|Frontline Battle Record|初級作戦記録|초급작전기록
2003|中级作战记录|中級作戰記錄|Tactical Battle Record|中級作戦記録|중급작전기록
2004|高级作战记录|高級作戰記錄|Strategic Battle Record|上級作戦記録|고급작전기록
3003|赤金|赤金|Pure Gold|純金|순금
3112|碳|碳|Carbon Stick|初級炭素材|카본
3113|碳素|碳素|Carbon Brick|中級炭素材|카본 번들
3114|碳素组|碳素組|Carbon Pack|上級炭素材|카본 팩
3211|先锋芯片|先鋒晶片|Vanguard Chip|初級先鋒SoC|뱅가드 칩
3212|先锋芯片组|先鋒晶片組|Vanguard Chip Pack|中級先鋒SoC|뱅가드 칩셋
3221|近卫芯片|近衛晶片|Guard Chip|初級前衛SoC|가드 칩
3222|近卫芯片组|近衛晶片組|Guard Chip Pack|中級前衛SoC|가드 칩셋
3231|重装芯片|重裝晶片|Defender Chip|初級重装SoC|디펜더 칩
3232|重装芯片组|重裝晶片組|Defender Chip Pack|中級重装SoC|디펜더 칩셋
3241|狙击芯片|狙擊晶片|Sniper Chip|初級狙撃SoC|스나이퍼 칩
3242|狙击芯片组|狙擊晶片組|Sniper Chip Pack|中級狙撃SoC|스나이퍼 칩셋
3251|术师芯片|術師晶片|Caster Chip|初級術師SoC|캐스터 칩
3252|术师芯片组|術師晶片組|Caster Chip Pack|中級術師SoC|캐스터 칩셋
3261|医疗芯片|醫療晶片|Medic Chip|初級医療SoC|메딕 칩
3262|医疗芯片组|醫療晶片組|Medic Chip Pack|中級医療SoC|메딕 칩셋
3271|辅助芯片|輔助晶片|Supporter Chip|初級補助SoC|서포터 칩
3272|辅助芯片组|輔助晶片組|Supporter Chip Pack|中級補助SoC|서포터 칩셋
3281|特种芯片|特種晶片|Specialist Chip|初級特殊SoC|스페셜리스트 칩
3282|特种芯片组|特種晶片組|Specialist Chip Pack|中級特殊SoC|스페셜리스트 칩셋
3301|技巧概要·卷1|技巧概要·卷1|Skill Summary - 1|アーツ学Ⅰ|스킬개론 제1권
3302|技巧概要·卷2|技巧概要·卷2|Skill Summary - 2|アーツ学Ⅱ|스킬개론 제2권
3303|技巧概要·卷3|技巧概要·卷3|Skill Summary - 3|アーツ学Ⅲ|스킬개론 제3권
3401|家具零件|傢俱零件|Furniture Part|家具パーツ|가구 부품
4001|龙门币|龍門幣|LMD|龍門幣|용문폐
4003|合成玉|合成玉|Orundum|合成玉|합성옥
4006|采购凭证|採購憑證|Purchase Certificate|購買資格証|구매증명서
30011|源岩|源岩|Orirock|源岩鉱|원암
30012|固源岩|固源岩|Orirock Cube|初級源岩|원암 큐브
30013|固源岩组|固源岩組|Orirock Cluster|中級源岩|원암 큐브 번들
30014|提纯源岩|提純源岩|Orirock Concentration|上級源岩|정제 원암
30021|代糖|代糖|Sugar Substitute|ブドウ糖|대체당
30022|糖|糖|Sugar|初級糖原|포도당
30023|糖组|糖組|Sugar Pack|中級糖原|포도당 번들
30024|糖聚块|糖聚塊|Sugar Lump|上級糖原|포도당 팩
30031|酯原料|酯原料|Ester|エステル原料|에스테르 원료
30032|聚酸酯|聚酸酯|Polyester|初級エステル|폴리에스테르
30033|聚酸酯组|聚酸酯組|Polyester Pack|中級エステル|폴리에스테르 번들
30034|聚酸酯块|聚酸酯塊|Polyester Lump|上級エステル|폴리에스테르 팩
30041|异铁碎片|異鐵碎片|Oriron Shard|異鉄の欠片|이철 조각
30042|异铁|異鐵|Oriron|初級異鉄|이철
30043|异铁组|異鐵組|Oriron Cluster|中級異鉄|이철 번들
30044|异铁块|異鐵塊|Oriron Block|上級異鉄|이철 팩
30051|双酮|雙酮|Diketon|アケトン試剤|디케톤
30052|酮凝集|酮凝集|Polyketon|初級アケトン|아케톤 응집체
30053|酮凝集组|酮凝集組|Aketon|中級アケトン|아케톤 응집체 번들
30054|酮阵列|酮陣列|Keton Colloid|上級アケトン|아케톤 팩
30061|破损装置|破損裝置|Damaged Device|破損装置|파손된 장치
30062|装置|裝置|Device|初級装置|장치
30063|全新装置|全新裝置|Integrated Device|中級装置|리뉴얼 장치
30064|改量装置|改量裝置|Optimized Device|上級装置|개량 장치
30073|扭转醇|扭轉醇|Loxic Kohl|合成コール|로식 콜
30074|白马醇|白馬醇|White Horse Kohl|上級合成コール|화이트 호스 콜
30083|轻锰矿|輕錳礦|Manganese Ore|マンガン|망간 광석
30084|三水锰矿|三水錳礦|Manganese Trihydrate|上級マンガン|망간 중합체
30093|研磨石|研磨石|Grindstone|砥石|연마석
30094|五水研磨石|五水研磨石|Grindstone Pentahydrate|上級砥石|고급연마석
30103|RMA70-12|RMA70-12|RMA70-12|RMA70-12|RMA70-12
30104|RMA70-24|RMA70-24|RMA70-24|RMA70-24|RMA70-24
30115|聚合剂|聚合劑|Polymerization Preparation|融合剤|중합제
30125|双极纳米片|雙極納米片|Bipolar Nanoflake|ナノフレーク|바이폴라 나노플레이크 칩
30135|D32钢|D32鋼|D32 Steel|D32鋼|D32강
30145|晶体电子单元|晶體電子單元|Crystalline Electronic Unit|結晶制御装置|결정 전자 장치
30155|烧结核凝晶|燒結核凝晶|Nucleic Crystal Sinter|焼結核凝晶|핵결정체 소결물
30165|重相位对映体|重相位對映體|Rephasic Enantiomer|重相位鏡像体|중위상 이성질체
31013|凝胶|凝膠|Coagulating Gel|人工ゲル|젤
31014|聚合凝胶|聚合凝膠|Polymerized Gel|融合ゲル|중합젤
31023|炽合金|熾合金|Incandescent Alloy|熾合金|열합금
31024|炽合金块|熾合金塊|Incandescent Alloy Block|上級熾合金|열합금 팩
31033|晶体元件|晶體元件|Crystalline Component|素子結晶|결정 부품
31034|晶体电路|晶體電路|Crystalline Circuit|結晶回路|결정 회로
31043|半自然溶剂|半自然溶劑|Semi-Synthetic Solvent|半自然溶剤|반합성 용제
31044|精炼溶剂|精煉溶劑|Refined Solvent|精錬溶剤|정제된 용제
31053|化合切削液|化合切削液|Compound Cutting Fluid|切削液|중합 절삭유
31054|切削原液|切削原液|Cutting Fluid Solution|上級切削液|절삭유 원액
31063|转质盐组|轉質鹽組|Transmuted Salt|転化塩|합성 소금 번들
31064|转质盐聚块|轉質鹽聚塊|Transmuted Salt Agglomerate|上級転化塩|합성 소금 팩
31073|褐素纤维|褐素纖維|Fuscous Fiber|褐素繊維|퓨신 섬유
31074|固化纤维板|固化纖維板|Solidified Fiber Board|硬化ファイバー基板|경화 섬유판
31083|环烃聚质|環烴聚質|Aggregate Cyclicene|炭化水素ポリマー|고리탄화수소 응집질
31084|环烃预制体|環烴預製體|Cyclicene Prefab|プレハブ式炭化水素|고리탄화수소 프리폼
31093|类凝结核|類凝結核|Coagulative Nodule|凝固核|유사 응결핵
31094|手性屈光体|手性屈光體|Chiral Refractor|カイラル屈光体|카이랄 굴광체
31103|液化高能气体|液化高能氣體|Liquefied High-Energy Gas|液化高エネルギーガス|액화 고에너지 가스
31104|液化醚吸聚体|液化醚吸聚體|Liquefied Ether Adsorbent|液化エーテル凝縮剤|액화 에테르 응집체
31113|电极单元|電極單元|Electrode Unit|電極ユニット|전극 유닛
31114|聚能动力单元|聚能動力單元|Energy Accumulation Motor Unit|集エネルギー動力ユニット|에너지 동력 유닛
"""

DROP_NAMES = frozenset(name for row in _ITEMS.splitlines() for name in row.split("|")[1:]) | {"EXP"}
