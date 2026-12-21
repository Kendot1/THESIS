"""Synthetic data only; no fetching, production records, model, dependencies, or writes."""
import copy
import io
import json
import unittest

from compare import compare, run

A,B="2025-01-01","2025-01-02"
SER={"region":"NCR","source_family":"da_daily_retail_price_range","product_category":"Synthetic staple",
     "product_name":"Synthetic item","product_variant":"Sample grade, whole","origin":"Local",
     "statistic":"market_listed_price","currency":"PHP","unit":"kg"}


def row(day,key,price,**changes):
    result={**SER,"date":day,"market_id":key,"edition_sha256":("a" if day==A else "b")*64,
            "observation":"not_reported" if price is None else "observed","price_php":price}
    result.update(changes)
    return result


def make_rows():
    return [row(A,"test:north","40.00"),row(A,"test:south","50.00"),row(A,"test:leaving","30.00"),
            row(A,"test:unpriced",None),row(B,"test:north","40.00"),row(B,"test:south","50.00"),
            row(B,"test:joining","90.00"),row(B,"test:unpriced",None)]


def output(rows=None): return compare(A,B,SER,make_rows() if rows is None else rows)


class MarketCohortTests(unittest.TestCase):
    def test_coverage_can_move_aggregate_with_no_matched_price_changes(self):
        result=output()
        self.assertEqual(result["all_priced_equal_weight"]["change"],{"php":"20.00","exact_numerator":20,"exact_denominator":1})
        subset=result["same_markets_equal_weight"]
        self.assertEqual((subset["first_mean"]["php"],subset["second_mean"]["php"],subset["change"]["php"]),
                         ("45.00","45.00","0.00"))
        self.assertEqual((subset["up"],subset["unchanged"],subset["down"]),(0,2,0))
        self.assertFalse(result["training_authorized"]);self.assertFalse(result["publication_authorized"])

    def test_opposite_signs_not_a_volatility_or_causal_conclusion(self):
        rows=make_rows(); rows[4]["price_php"]="39.00"
        result=output(rows)
        self.assertEqual(result["all_priced_equal_weight"]["change"],
                         {"php":"19.67","exact_numerator":59,"exact_denominator":3})
        same=result["same_markets_equal_weight"]
        self.assertEqual(same["change"],{"php":"-0.50","exact_numerator":-1,"exact_denominator":2})
        self.assertEqual((same["up"],same["unchanged"],same["down"]),(0,1,1))
        self.assertIn("neither is the official",result["basis"])

    def test_lists_missing_prices_and_market_churn_separately(self):
        rows=make_rows()+[row(A,"test:one-sided","20.00"),row(B,"test:one-sided",None)]
        counts=output(rows)["coverage"]
        self.assertEqual([counts[k] for k in ("first_listed","second_listed","first_priced","second_priced",
                                              "overlap_listed","overlap_priced","overlap_missing_either")],
                         [5,5,4,3,4,2,2])
        self.assertEqual(counts["paired_ids"],["test:north","test:south"])
        self.assertEqual(counts["first_only_ids"],["test:leaving"]);self.assertEqual(counts["second_only_ids"],["test:joining"])
        self.assertEqual(counts["first_missing_ids"],["test:unpriced"])
        self.assertEqual(counts["second_missing_ids"],["test:one-sided","test:unpriced"])

    def test_unchanged_panel_and_up_down_counts(self):
        same=[row(A,"a","5.05"),row(B,"a","5.06"),row(A,"b","7.10"),row(B,"b","7.09")]
        r=output(same);p=r["same_markets_equal_weight"]
        self.assertEqual(p["change"],r["all_priced_equal_weight"]["change"])
        self.assertEqual((p["up"],p["down"],p["unchanged"]),(1,1,0))
        self.assertEqual(r,output(same[::-1]))

    def test_no_overlap_or_only_missing_pairs_never_means_zero_change(self):
        for rows in ([row(A,"a","3.00"),row(B,"b","3.00")],
                     [row(A,"a",None),row(B,"a","4.51")],
                     [row(A,"a",None),row(B,"a",None)]):
            with self.subTest(rows=rows):
                r=output(rows)
                self.assertEqual(r["same_markets_equal_weight"]["status"],"no_common_numeric_observations")
                self.assertIsNone(r["same_markets_equal_weight"]["change"])
                self.assertIsNone(r["same_markets_equal_weight"]["first_mean"])
        n=output([row(A,"a",None),row(B,"a","4.51")])["all_priced_equal_weight"]
        self.assertIsNone(n["change"]);self.assertIsNone(n["first_mean"]);self.assertEqual(n["second_mean"]["php"],"4.51")

    def test_daily_values_and_delta_are_exact_before_display_rounding(self):
        # Each displayed mean rounds to a cent; the true difference is not rounded-mean subtraction.
        values=[row(A,"a","1.00"),row(A,"b","1.00"),row(A,"c","1.01"),
                row(B,"a","1.00"),row(B,"b","1.01"),row(B,"c","1.01")]
        mean=output(values)["same_markets_equal_weight"]
        self.assertEqual([mean[k]["php"] for k in ("first_mean","second_mean","change")],["1.00","1.01","0.00"])
        self.assertEqual((mean["change"]["exact_numerator"],mean["change"]["exact_denominator"]),(1,300))
        self.assertEqual(output([row(A,"a","1.00"),row(A,"b","1.00"),row(B,"a","0.99"),row(B,"b","1.00")])
                         ["same_markets_equal_weight"]["change"]["php"],"-0.01")

    def test_mismatched_rows_and_source_editions_fail_closed(self):
        bad={"region":"Other","source_family":"daily_price_index","product_category":"Other","product_name":"Other",
             "product_variant":"Other grade","origin":"Imported","statistic":"market_average","currency":"USD",
             "unit":"piece","date":"2025-01-03","edition_sha256":"c"*64}
        for key,value in bad.items():
            with self.subTest(key=key),self.assertRaises(ValueError):
                rows=make_rows();rows[0][key]=value;output(rows)
        rows=make_rows()
        for entry in rows:entry["edition_sha256"]="a"*64
        with self.assertRaises(ValueError):output(rows)
        for kind in ("imputed","copied","forecast",""):
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                rows=make_rows();rows[0]["observation"]=kind;output(rows)

    def test_missing_or_duplicate_identities_even_with_agreeing_prices(self):
        for key in make_rows()[0]:
            with self.subTest(missing=key),self.assertRaises(ValueError):
                rows=make_rows();del rows[0][key];output(rows)
        for marker in ("",None,"?","unknown"," City  ","TEST:NORTH"):
            with self.subTest(market=marker),self.assertRaises(ValueError):
                rows=make_rows();rows[0]["market_id"]=marker;output(rows)
        for changed in (None,"49.00","40.00"):
            with self.subTest(duplicate=changed),self.assertRaises(ValueError):
                output(make_rows()+[row(A,"test:north",changed)])
        with self.assertRaises(ValueError):output(make_rows()+[row(A,"test:new","5.00",is_imputed=True)])

    def test_prices_use_exact_positive_strings_and_explicit_missing(self):
        for val in (False,True,1.2,1,0,None,"","0.00","-1.07","NaN","Infinity","1e2","12.333","01.00",
                    "4–5","12..3","12/kg","1,020.00","123456789.00"):
            with self.subTest(val=val),self.assertRaises(ValueError):
                rows=make_rows();rows[0]["price_php"]=val;output(rows)
        with self.assertRaises(ValueError):
            rows=make_rows();rows[0]["observation"]="not_reported";output(rows)
        for good in ("0.01","1","12.5","124.99"):
            with self.subTest(good=good):
                self.assertEqual(output([row(A,"a",good),row(B,"a",good)])["same_markets_equal_weight"]["unchanged"],1)

    def test_schema_date_and_explicit_series_policy(self):
        for first,second in ((B,A),(A,A),("20250101",B),("2025-1-1",B),("2025-01-01T00:00:00",B)):
            with self.subTest(first=first,second=second),self.assertRaises(ValueError):compare(first,second,SER,make_rows())
        with self.assertRaises(ValueError):output([row(A,"a","1.00")])
        for k in SER:
            with self.subTest(series=k),self.assertRaises(ValueError):compare(A,B,{key:v for key,v in SER.items() if key!=k},make_rows())
        for k,v in [("unit","P/UNIT"),("source_family","daily_price_index"),("statistic","headline_average"),("origin","unknown")]:
            spec={**SER,k:v};rows=make_rows()
            for r in rows:r[k]=v
            with self.subTest(k=k),self.assertRaises(ValueError):compare(A,B,spec,rows)

    def test_json_entrypoint_rejects_duplicate_keys_and_emits_nothing_on_error(self):
        data={"first_date":A,"second_date":B,"series":SER,"rows":make_rows()}
        original=copy.deepcopy(data)
        dest=io.StringIO();run(io.BytesIO(json.dumps(data).encode()),dest)
        self.assertEqual(json.loads(dest.getvalue()),output());self.assertEqual(data,original)
        for raw in ('{"first_date":"2025-01-01","first_date":"2025-01-02"}','[]',
                    json.dumps({**data,"rows":[]})):
            dest=io.StringIO()
            with self.subTest(raw=raw[:35]),self.assertRaises(ValueError):run(io.BytesIO(raw.encode()),dest)
            self.assertEqual(dest.getvalue(),"")
