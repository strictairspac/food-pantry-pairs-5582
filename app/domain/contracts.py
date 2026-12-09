PROFILE={"title":"栖谷粮站·双主粮替换单","summary":"栖谷 8 人社区常温粮站根据家庭人数、饮食标签和原料交叉接触申报，从两组可互替的主粮配套中发放同批组合。","direction":"硬禁限、多样性重排与库存兑现","object":"救济家庭膳食限制、两袋主粮配套与批次安全声明","outcome":"附追溯标签、安全回避理由和同批冻结凭证的主粮发放单","workflow":["08:20 导入每个供应批的原料和交叉接触声明。","09:00 格外核对上游未填的原料声明。","09:10 家庭出示人数与避让标签。","09:15 从不同供应商的谷物和豆类组合挑选。","09:20 确认配套时同扣两个原料批。","09:30 供应方停用一批原料，后续检索即时切换。"]}
RECORDS=[
{"id":"G-RICE","kind":"lot","family":"grain","label":"糙米","supplier":"s01","diet":["plant"],"allergens":[],"cross":[],"per_bag":2,"stock":10,"best_before":28,"state":"open"},
{"id":"G-MILL","kind":"lot","family":"grain","label":"小米","supplier":"s02","diet":["plant"],"allergens":[],"cross":[],"per_bag":3,"stock":12,"best_before":30,"state":"open"},
{"id":"P-LENT","kind":"lot","family":"pulse","label":"扁豆","supplier":"s03","diet":["plant"],"allergens":[],"cross":[],"per_bag":2,"stock":10,"best_before":29,"state":"open"},
{"id":"P-PEAS","kind":"lot","family":"pulse","label":"干豌豆","supplier":"s04","diet":["plant"],"allergens":[],"cross":["peanut"],"per_bag":4,"stock":6,"best_before":33,"state":"open"},
{"id":"P-MUNG","kind":"lot","family":"pulse","label":"绿豆","supplier":"s05","diet":["plant"],"allergens":[],"cross":None,"per_bag":3,"stock":20,"best_before":27,"state":"open"},
]
POLICY={"diets":["plant"],"allergies":["peanut","wheat","soy"],"min_days":2,"max_bags":5,"list_size":5}
OTHER_POLICY={**POLICY,"min_days":4}
Q={"people":4,"day":20,"diet":"plant","avoid":["peanut"]}
DEMOS=[(Q,"G-RICE+P-LENT"),({**Q,"avoid":[]},"G-RICE+P-LENT"),({**Q,"day":28},None),({**Q,"people":3},"G-MILL+P-LENT")]
COMMANDS={"quarantine_lot":"根据供应商安全通知停止批号的发放。","issue_pair":"现场重验配套、发放预算和库存后，原子扣除两种原料。"}
