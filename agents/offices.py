"""Companies from outside Europe that have an office in one of our main countries count as companies there (outside in config/target.json). Pat chose this on 2 January 2027.
The office is proven by the people whom we know: so many of them work there for this company. Then its country is the one where most of them are, as it is for other foreign companies in the lead database, so the right person and the right language follow by themselves.
Where the head office is stays in 'facts'. Nobody is asked, and nothing is guessed."""
import collections

from engine import enrich, facts

CFG = enrich.CFG["outside"]


def found(db) -> dict[str, tuple[str, str, collections.Counter]]:
    """-> {account id: (where the head office is, where our office is, how many people we know in each of our countries)}"""
    at, seats = collections.defaultdict(collections.Counter), {}
    marks = lambda xs: ", ".join("?" * len(xs))
    for r in db.execute(f"select a.id, a.country as seat, p.country, count(*) as n from accounts a join people p on p.account_id = a.id where a.country in ({marks(CFG['countries'])}) and p.country in ({marks(enrich.REGION)}) group by a.id, a.country, p.country", (*CFG["countries"], *enrich.REGION)).fetchall():
        at[r["id"]][r["country"]], seats[r["id"]] = r["n"], r["seat"]
    return {i: (seats[i], min(c, key=lambda k: (-c[k], k)), c) for i, c in at.items() if sum(c.values()) >= CFG["people"]}


def run(db) -> dict:
    n = collections.Counter()
    for i, (seat, here, c) in found(db).items() if CFG["countries"] else ():
        facts.save(db, i, {"country": (here, f"Head office: {seat}. {c[here]} of the people whom we know there work in {here}", "")})
        n[here] += 1
    return {"companies with an office here": sum(n.values()), **n} if n else {"offices": "nothing new"}
