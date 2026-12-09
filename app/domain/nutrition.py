from dataclasses import dataclass
from itertools import product


def integer(value,label,low,high):
    if type(value) is not int or not low<=value<=high:
        raise ValueError(f"invalid {label}")
    return value


def labels(value):
    if not isinstance(value,list) or any(not isinstance(item,str) or not item for item in value):
        raise ValueError("incomplete ingredient declarations")
    return frozenset(value)


@dataclass(frozen=True)
class Household:
    people:int
    day:int
    diet:str
    avoid:frozenset

    @classmethod
    def parse(cls,query,policy):
        diet=query.get("diet")
        avoid=labels(query.get("avoid"))
        if diet not in policy["diets"] or avoid-set(policy["allergies"]):
            raise ValueError("unsupported dietary requirement")
        return cls(integer(query.get("people"),"household",1,18),integer(query.get("day"),"pickup day",1,366),diet,avoid)


@dataclass(frozen=True)
class Lot:
    row:dict
    bags:int
    servings:int
    remain_days:int

    @classmethod
    def from_row(cls,row,household,policy):
        days=integer(row.get("best_before"),"best before",1,366)-household.day
        hazards=labels(row.get("cross"))|labels(row.get("allergens"))
        if not hazards<=set(policy["allergies"]):
            raise ValueError("unknown ingredient cap")
        if row.get("state")!="open" or days<policy["min_days"] or household.diet not in labels(row.get("diet")) or hazards&household.avoid:
            return None
        size=integer(row.get("per_bag"),"servings per bag",1,20)
        stock=integer(row.get("stock"),"shelf quantity",0,100000)
        bags=-(-household.people//size)
        if bags>stock or bags>policy["max_bags"]:
            return None
        return cls(row,bags,bags*size,days)


def combine(grains,pulses,people):
    pairs=[]
    for grain,pulse in product(grains,pulses):
        early=min(grain.remain_days,pulse.remain_days)
        surplus=grain.servings+pulse.servings-2*people
        ident=grain.row["id"]+"+"+pulse.row["id"]
        entries=[{"id":lot.row["id"],"label":lot.row["label"],"bags":lot.bags,"servings":lot.servings,
                  "supplier":lot.row["supplier"]} for lot in (grain,pulse)]
        pairs.append({"id":ident,"lots":entries,"surplus":surplus,"min_shelf_days":early})
    return pairs
