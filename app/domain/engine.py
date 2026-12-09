from collections import Counter

from .nutrition import Household, Lot, combine


def diverse(pairs,limit):
    usage=Counter()
    result=[]
    while pairs and len(result)<limit:
        def rank(row):
            suppliers=[item["supplier"] for item in row["lots"]]
            return (sum(usage[item] for item in set(suppliers)),row["surplus"],row["min_shelf_days"],
                    len(suppliers)-len(set(suppliers)),row["id"])
        picked=min(pairs,key=rank)
        result.append(picked)
        pairs.remove(picked)
        usage.update(item["supplier"] for item in picked["lots"])
    return result


def candidates(query, records,policy):
    need=Household.parse(query,policy)
    groups={"grain":[],"pulse":[]}
    excluded=Counter()
    for row in records:
        if row.get("kind")!="lot" or row.get("family") not in groups:
            continue
        try:
            lot=Lot.from_row(row,need,policy)
            if not isinstance(row.get("supplier"),str) or not isinstance(row.get("label"),str):
                raise ValueError("invalid supplier records")
        except ValueError:
            excluded["unsafe_or_missing_declaration"]+=1
            continue
        if lot is None:
            excluded["unavailable_or_ineligible"]+=1
            continue
        groups[row["family"]].append(lot)
    return combine(groups["grain"],groups["pulse"],need.people),excluded


def evaluate(query,records,policy,context):
    pairs,excluded=candidates(query,records,policy)
    return {"items":diverse(pairs,policy["list_size"]),"excluded":dict(excluded)}
