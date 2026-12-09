import re

from .engine import candidates


REF=re.compile(r"[a-zA-Z0-9_-]{2,45}")


def issue(payload,records,policy,context):
    ref=payload.get("intake")
    query=payload.get("request")
    selected=payload.get("pair")
    if not isinstance(ref,str) or not REF.fullmatch(ref) or not isinstance(query,dict):
        raise ValueError("use an intake reference and household request")
    key=f"issued-{ref}"
    previous=next((row for row in records if row["id"]==key),None)
    if previous:
        if (query,selected)!=(previous["query"],previous["pair"]):
            raise ValueError("intake already has a different allocation")
        return {"response":{"id":key,"pair":selected,"already_issued":True}}
    options,_=candidates(query,records,policy)
    matching=next((item for item in options if item["id"]==selected),None)
    if matching is None:
        raise ValueError("pair no longer meets household or inventory constraints")
    by_id={row["id"]:row for row in records if row.get("kind")=="lot"}
    changes=[]
    for lot in matching["lots"]:
        state=by_id[lot["id"]]
        changes.append({**state,"stock":state["stock"]-lot["bags"]})
    changes.append({"id":key,"kind":"intake","query":query,"pair":selected,"lots":matching["lots"],
                    "generation_seen":context["generation"]})
    return {"changes":changes,"response":{"id":key,"pair":selected,"lots":matching["lots"]}}


def apply(command,payload,records,policy,context):
    if command=="issue_pair":
        return issue(payload,records,policy,context)
    if command!="quarantine_lot":
        raise ValueError("unknown pantry operation")
    lot=next((row for row in records if row["id"]==payload.get("id") and row.get("kind")=="lot"),None)
    cause=payload.get("cause")
    if lot is None or cause not in ("label_recall","seal_failure","contamination_review"):
        raise ValueError("a known lot and quarantine cause are required")
    if lot["state"]!="open":
        raise ValueError("lot already removed from issue")
    return {"changes":[{**lot,"state":"quarantined","cause":cause}],
            "response":{"id":lot["id"],"state":"quarantined"}}
