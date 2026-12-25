import importlib.util
import pathlib
import unittest
from unittest.mock import patch


SCRIPT = pathlib.Path(__file__).parents[1] / "scripts" / "hkex-share-capital.py"
SPEC = importlib.util.spec_from_file_location("hkex_share_capital", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ParseOfficialShareCapitalTest(unittest.TestCase):
    def test_search_result_uses_hkex_headline_category(self):
        html = b'''<tr><td class="release-time">06/01/2023 18:50</td><td>
        <div class="headline">Monthly Returns<br/></div><div class="doc-link">
        <a href="/listedco/listconews/sehk/2023/0106/2023010601199.pdf">
        Monthly Return of Equity Issuer for December 2022</a></div></td></tr>'''
        with patch.object(MODULE, "request_bytes", return_value=html):
            rows = MODULE.search_filings(7609, MODULE.date(2023, 1, 1), MODULE.date(2023, 1, 31))
        self.assertEqual(rows[0]["document_id"], "2023010601199")
        self.assertIn("Monthly Returns", rows[0]["title"])

    def test_old_monthly_return(self):
        text = """
        Monthly Return of Equity Issuer
        For the month ended: 31 December 2022
        II. Movements in Issued Shares
        Type of shares Ordinary shares Class of shares Not applicable Listed on SEHK
        Stock code 00700
        Balance at close of the month 9,568,738,935
        III. Details of Movements
        """
        row = MODULE.parse_monthly(text, "00700")
        self.assertEqual(row["effective_date"].isoformat(), "2022-12-31")
        self.assertEqual(row["issued_shares"], 9568738935)
        self.assertEqual(row["treasury_shares"], 0)

    def test_new_monthly_return_with_treasury(self):
        text = """
        For the month ended: 31 July 2026
        II. Movements in Issued Shares and/or Treasury Shares
        Class of shares Ordinary shares Type of shares Not applicable Listed on SEHK
        Stock code (if listed) 00700
        Balance at close of the month 9,082,721,689 12,000 9,082,733,689
        III. Details of Movements
        """
        row = MODULE.parse_monthly(text, "00700")
        self.assertEqual(row["issued_shares_ex_treasury"], 9082721689)
        self.assertEqual(row["treasury_shares"], 12000)
        self.assertEqual(row["issued_shares"], 9082733689)

    def test_reit_monthly_return_uses_issued_units(self):
        text = """
        Monthly Return for Collective Investment Scheme on Movements in Units
        For the month ended: 31 January 2026
        I. Movements in Issued Units and/or Treasury Units
        1. Stock code 00823
        Balance at close of preceding month 2,587,349,678 17,336,700 2,604,686,378
        Balance at close of the month 2,598,939,023 17,336,700 2,616,275,723
        II. Details of Movements in Issued Units and/or Treasury Units
        """
        row = MODULE.parse_monthly(text, "00823")
        self.assertEqual(row["issued_shares_ex_treasury"], 2598939023)
        self.assertEqual(row["treasury_shares"], 17336700)
        self.assertEqual(row["issued_shares"], 2616275723)
        self.assertEqual(row["share_class"], "listed units")

    def test_old_next_day_disclosure(self):
        text = """
        Type of shares Ordinary shares Class of shares Not applicable Listed on SEHK
        Stock code (if listed) 00700
        Closing balance as at (Note 8) 19 January 2023 9,568,209,666
        """
        row = MODULE.parse_next_day(text, "00700")
        self.assertEqual(row["effective_date"].isoformat(), "2023-01-19")
        self.assertEqual(row["issued_shares"], 9568209666)

    def test_new_next_day_disclosure_with_treasury(self):
        text = """
        Class of shares Ordinary shares Type of shares Not applicable Listed on SEHK
        Stock code (if listed) 00700
        Closing balance as at (Notes 5 and 6) 06 July 2026 9,092,370,719 0 9,092,370,719
        """
        row = MODULE.parse_next_day(text, "00700")
        self.assertEqual(row["effective_date"].isoformat(), "2026-07-06")
        self.assertEqual(row["issued_shares_ex_treasury"], 9092370719)

    def test_wvr_next_day_disclosure_with_long_event_table(self):
        text = """
        Class of shares WVR ordinary shares Type of shares B Listed on the Exchange Yes
        Stock code (if listed) 01024 Description
        """ + ("event details\n" * 450) + """
        Closing balance as at (Notes 5 and 6) 19 January 2026 3,658,873,609 0 3,658,873,609
        """
        row = MODULE.parse_next_day(text, "01024")
        self.assertEqual(row["effective_date"].isoformat(), "2026-01-19")
        self.assertEqual(row["issued_shares"], 3658873609)
        self.assertEqual(row["share_class"], "WVR ordinary shares")

    def test_header_is_not_an_instrument_and_old_combined_disclosure_is_invalid(self):
        body = """Share Capital Movement
Stock code: 02359
Class of shares
Ordinary shares
Type of shares
Class A
Stock code (if listed)
--
Listed on the exchange
No
Closing balance as at 30 November 2026 2,463,579,015 9,701,231 2,473,280,246"""
        with self.assertRaises(LookupError):
            MODULE.parse_capital(body, "02359", False)
        with self.assertRaises(LookupError):
            MODULE.parse_next_day("""Stock code (if listed) 01347 Description Shares listed on SEHK and SSE
Closing balance as at 09 September 2026 1,928,494,794 0 1,928,494,794""", "01347")

    def test_new_monthly_only_listed_class_ex_treasury(self):
        body = """Monthly Confirmation on Movements in Securities
Stock code: 02359
Revised monthly balance of November 2026
Class of shares
Ordinary shares
Type of shares
Class H
Stock code (if listed)
02359
Listed on the exchange
Yes
A. Authorised / Registered shares
Closing balance 561,623,820 1 561,623,820
B. Issued shares and / or treasury shares
Stock code: 02359
Closing balance 541,474,920 20,148,900 561,623,820
Class of shares
Ordinary shares
Type of shares
Class A
Stock code (if listed)
--
Listed on the exchange
No
B. Issued shares and / or treasury shares
Closing balance 2,463,579,015 9,701,231 2,473,280,246"""
        row, = MODULE.parse_capital(body, "02359", True)
        self.assertEqual(row["effective_date"].isoformat(), "2026-11-30")
        self.assertEqual(row["issued_shares_ex_treasury"], 541474920)
        self.assertIn("Class H", row["share_class"])

    def test_new_movements_are_effective_on_event_day_even_across_pages(self):
        rows = MODULE.parse_capital("""Share Capital Movement
Stock code: 01347
Stock code (if listed)
01347
Listed on the exchange
Yes
B. Issued shares and / or treasury shares
25 November 2026
Opening balance
Closing balance as at 31 October 2026
1,329,976,402 0 1,329,976,402
Closing balance 1,329,978,402 0 1,329,978,402
26 November 2026
Share Capital Movement
Stock code: 01347 and 81347
Opening balance
Closing balance as at 25 November 2026
1,329,978,402 0 1,329,978,402
Closing balance 1,329,979,402 0 1,329,979,402""", "01347", False)
        self.assertEqual([(r["effective_date"].day,r["issued_shares"]) for r in rows],
                         [(25,1329978402),(26,1329979402)])

    def test_never_borrow_balance_from_adjacent_class(self):
        with self.assertRaises(ValueError):
            MODULE.parse_next_day("""Stock code (if listed) 02476
2. Class of shares Ordinary shares Type of shares A Listed on the Exchange No
Stock code (if listed) 300476
Closing balance as at 25 November 2026 872,215,970 341,343 872,557,313""", "02476")

    def test_rejects_inconsistent_totals(self):
        text = """
        For the month ended: 31 July 2026
        II. Movements in Issued Shares and/or Treasury Shares
        Class of shares Ordinary shares Listed on SEHK
        Stock code (if listed) 00700
        Balance at close of the month 100 20 999
        III. Details of Movements
        """
        with self.assertRaises(ValueError):
            MODULE.parse_monthly(text, "00700")


if __name__ == "__main__":
    unittest.main()
