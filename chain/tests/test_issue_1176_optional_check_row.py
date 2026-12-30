"""#1176: a check row without backticks is still a decision, and a rejected verdict is kept."""
import unittest

from test_issue_774_optional_red_checks import HEAD, OPTIONAL, OptionalCheckReview

RED = [{"name": OPTIONAL, "state": "red"}]


def verdict(row, accepts="- behavior - met by x.py:1 - proven by test"):
    return (f"PASS\nhead {HEAD}\nAccepts:\n{accepts}\nOptional check decisions:\n{row}\n"
            "Commands:\n- focused check\nNot read: none\nFindings:\nnone\nFollow-up: none\n")


class UnbacktickedRowTest(OptionalCheckReview):
    def missing(self, row, issue="", **kw):
        return self.pc.missing_optional_check_reviews(verdict(row, **kw), RED, issue)

    def test_row_without_backticks_counts(self):
        for row in (f"- {OPTIONAL} — unrelated: the threads were resolved by a bot.",
                    f"- **{OPTIONAL}**: unrelated, the threads were resolved by a bot.",
                    f"- {OPTIONAL} (optional check run): unrelated, the threads were resolved by a bot."):
            self.assertEqual(self.missing(row), [], row)

    def test_another_checks_row_does_not_count(self):
        for row in (f"- {OPTIONAL}-extra: unrelated, the threads were resolved by a bot.",
                    f"- other: unrelated, {OPTIONAL} is not what this is about."):
            self.assertEqual(self.missing(row), [OPTIONAL], row)

    def test_accepts_row_without_backticks_counts(self):
        row = f"- {OPTIONAL}: also red on the base for another reason, the same test fails there."
        self.assertEqual(self.missing(row, issue=f"The `{OPTIONAL}` check is green.",
                                      accepts=f"- {OPTIONAL} - NOT MET"), [])

    def test_rejected_verdict_is_kept(self):
        first = verdict("none")
        self.review_brief([first, first])
        kept = list(self.pc.WORK.rglob("verdict.rejected.md"))
        self.assertEqual([p.read_text() for p in kept], [first])


del OptionalCheckReview

if __name__ == "__main__":
    unittest.main()
