"""Offline, descriptive comparison of reviewed single-product DA retail-market observations."""
import json
import re
import sys
from datetime import date
from fractions import Fraction

SERIES = ("region", "source_family", "product_category", "product_name", "product_variant",
          "origin", "statistic", "currency", "unit")
FIELDS = {*SERIES, "date", "market_id", "edition_sha256", "observation", "price_php"}
STATISTICS = {"market_listed_price", "market_prevailing", "market_average", "market_low", "market_high"}
UNKNOWN = {"unknown", "unspecified", "n/a", "na", "none", "null", "-", "?", "all", "unverified"}
ID = re.compile(r"[a-z0-9]+(?:[-_.:][a-z0-9]+)*", re.ASCII)
HASH = re.compile(r"[a-f0-9]{64}", re.ASCII)
PRICE = re.compile(r"(0|[1-9][0-9]{0,7})(?:\.([0-9]{1,2}))?", re.ASCII)
MAX_ROWS, MAX_INPUT = 20000, 8 * 1024 * 1024


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _day(value):
    _need(type(value) is str and len(value)==10, "Expected a canonical ISO date")
    parsed=date.fromisoformat(value)
    _need(parsed.isoformat()==value, "Expected a canonical ISO date")
    return parsed


def _token(value):
    return (type(value) is str and 0<len(value)<=128 and value.strip()==value and
            value.isprintable() and value.casefold() not in UNKNOWN)


def _cents(row):
    if row["observation"]=="not_reported":
        _need(row["price_php"] is None, "An explicitly missing observation must have a null price")
        return None
    _need(row["observation"]=="observed", "Only observed or explicitly not-reported rows are supported")
    text=row["price_php"]
    m=PRICE.fullmatch(text) if type(text) is str else None
    _need(m is not None, "Use one canonical positive price string in pesos with at most two decimal places")
    value=int(m[1])*100+int((m[2] or "").ljust(2,"0"))
    _need(value>0, "An observed price must be positive; missing is not zero")
    return value


def _value(pesos):
    if pesos is None:
        return None
    scaled=abs(pesos)*100
    quotient,remainder=divmod(scaled.numerator,scaled.denominator)
    cents=quotient+(2*remainder>=scaled.denominator)
    prefix="-" if pesos<0 and cents else ""
    return {"php":f"{prefix}{cents//100}.{cents%100:02d}",
            "exact_numerator":pesos.numerator,"exact_denominator":pesos.denominator}


def _means(first,second):
    # Integer centavos and rational division; calculate the delta before display rounding.
    mean_a=Fraction(sum(first),100*len(first)) if first else None
    mean_b=Fraction(sum(second),100*len(second)) if second else None
    delta=mean_b-mean_a if mean_a is not None and mean_b is not None else None
    return {"first_n":len(first),"second_n":len(second),"first_mean":_value(mean_a),
            "second_mean":_value(mean_b),"change":_value(delta)}


def compare(first_date,second_date,series,rows):
    """Compare one exact market-level series; this does not authenticate PDFs, forecast or train."""
    first,second=_day(first_date),_day(second_date)
    _need(first<second, "Two distinct dates in increasing order are required")
    _need(type(series) is dict and set(series)==set(SERIES) and all(_token(v) for v in series.values()),
          "Incomplete, unknown or ambiguous series identity")
    _need(series["region"]=="NCR" and series["source_family"]=="da_daily_retail_price_range",
          "Expected a reviewed NCR market sheet, not a headline or a different coverage area")
    _need(series["statistic"] in STATISTICS and series["currency"]=="PHP" and series["unit"] in {"kg","piece","liter"},
          "Unsupported market statistic, currency or physical denominator")
    _need(type(rows) is list and 0<len(rows)<=MAX_ROWS, "Supply a bounded, nonempty list of reviewed market rows")
    data={first_date:{},second_date:{}}
    editions={}
    for row in rows:
        _need(type(row) is dict and set(row)==FIELDS, "Missing or unexpected row fields")
        _need(all(type(row[k]) is str and row[k]==series[k] for k in SERIES),
              "Mixed region, source family, product, origin, statistic, currency or unit")
        stamp=row["date"]
        _need(type(stamp) is str and stamp in data, "Row outside the exact requested dates")
        key=row["market_id"]; digest=row["edition_sha256"]
        _need(_token(key) and ID.fullmatch(key) is not None, "Expected an explicit, stable canonical market ID")
        _need(type(digest) is str and HASH.fullmatch(digest) is not None, "Missing source edition identity")
        _need(editions.setdefault(stamp,digest)==digest, "Multiple source editions on a single date")
        _need(key not in data[stamp], "Duplicate market, product, date, statistic and unit, even if prices agree")
        data[stamp][key]=_cents(row)
    a,b=data[first_date],data[second_date]
    _need(a and b, "Both dates must contain listed market records")
    _need(editions[first_date]!=editions[second_date], "One single-day report edition cannot establish two dates")
    overlap=set(a)&set(b)
    paired=sorted(k for k in overlap if a[k] is not None and b[k] is not None)
    da=[a[k] for k in paired]; db=[b[k] for k in paired]
    comparisons=[y-x for x,y in zip(da,db)]
    up=sum(v>0 for v in comparisons);flat=sum(v==0 for v in comparisons)
    return {
        "contract":"foodcast_descriptive_market_cohort_v1","first_date":first_date,"second_date":second_date,
        "series":dict(series),"edition_sha256_by_date":editions,
        "coverage":{"first_listed":len(a),"second_listed":len(b),"first_priced":sum(v is not None for v in a.values()),
                    "second_priced":sum(v is not None for v in b.values()),"overlap_listed":len(overlap),
                    "overlap_priced":len(paired),"overlap_missing_either":len(overlap)-len(paired),
                    "first_only_ids":sorted(a.keys()-b.keys()),"second_only_ids":sorted(b.keys()-a.keys()),
                    "first_missing_ids":sorted(k for k in a if a[k] is None),
                    "second_missing_ids":sorted(k for k in b if b[k] is None),"paired_ids":paired},
        "all_priced_equal_weight":_means([v for v in a.values() if v is not None],
                                          [v for v in b.values() if v is not None]),
        "same_markets_equal_weight":{**_means(da,db),
                    "status":"paired" if paired else "no_common_numeric_observations",
                    "up":up,"unchanged":flat,"down":len(paired)-flat-up},
        "basis":"Means use only the supplied market rows, one vote per market; neither is the official headline index.",
        "interpretation":"These two dates do not establish typical volatility, forecast accuracy, or why any change occurred.",
        "training_authorized":False,"publication_authorized":False,
    }


def _keys(pairs):
    out={}
    for k,v in pairs:
        _need(k not in out,"Duplicate JSON key")
        out[k]=v
    return out


def run(stream, result):
    blob=stream.read(MAX_INPUT+1)
    _need(len(blob)<=MAX_INPUT, "Input exceeds the research utility's byte limit")
    obj=json.loads(blob,object_pairs_hook=_keys)
    _need(type(obj) is dict and set(obj)=={"first_date","second_date","series","rows"}, "Unexpected input schema")
    report=compare(**obj)
    json.dump(report,result,ensure_ascii=False,sort_keys=True,indent=2)
    result.write("\n")


if __name__=="__main__":
    try:
        run(sys.stdin.buffer,sys.stdout)
    except (ValueError,TypeError,RecursionError) as e:
        print(f"Market comparison held: {e}",file=sys.stderr)
        raise SystemExit(2)
