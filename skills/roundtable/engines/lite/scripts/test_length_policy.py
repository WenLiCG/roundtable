import importlib.util
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("local_length_policy", HERE / "length_policy.py")
length = importlib.util.module_from_spec(spec)
spec.loader.exec_module(length)

class LengthPolicyTest(unittest.TestCase):
    def test_shared_rendered_fixtures(self):
        for row in json.loads((HERE / "length-fixtures.json").read_text()):
            for metric in ("mixed", "characters", "words"):
                with self.subTest(text=row["text"], metric=metric):
                    self.assertEqual(length.count_text(row["text"], metric), row[metric])

    def test_literal_math_delimiters_and_code_precedence(self):
        for source, visible in (
            ('$x*y$', 'x*y'), ('$a<b>c$', 'a<b>c'),
            (r'\(x*y\)', 'x*y'), (r'\[a<b>c\]', 'a<b>c'),
            ('$$\nx*y\n$$', '\nx*y\n'),
            ('`$x*y$`', '$x*y$'), (r'`\(x*y\)`', r'\(x*y\)'),
            ('cost $5', 'cost $5'), ('cost $5 and $10', 'cost $5 and $10'),
            (r'\$5', '$5'), ('$x`*`y$', '$x*y$'),
        ):
            with self.subTest(source=source):
                self.assertEqual(length.visible_text(source), visible)

    def test_currency_and_math_do_not_share_dollar_delimiters(self):
        source = 'cost $5 and $10; $x*y$'
        self.assertEqual(length.visible_text(source), 'cost $5 and $10; x*y')
        self.assertEqual(length.count_text(source, 'mixed'), 10)
        self.assertEqual(length.count_text(source, 'characters'), 16)
        self.assertEqual(length.visible_text(r'$x\$y$'), r'x\$y')
        self.assertEqual(length.visible_text(r'$x\$$'), r'x\$')

    def test_raw_byte_limit(self):
        text="**中** [x](https://hidden.example)"
        self.assertEqual(length.count_text(text,"bytes"),len(text.encode("utf-8")))

    def test_exact_bound_and_soft(self):
        for kind in ("hard", "soft"):
            c = length.normalize_constraints({"kind":kind,"limit":3,"scope":"answer","metric":"mixed","when":"final"})
            self.assertTrue(length.measure("甲乙丙", c)[0]["met"])
            self.assertFalse(length.measure("甲乙丙丁", c)[0]["met"])
            self.assertEqual(length.measure("甲乙丙丁", c)[0]["kind"], kind)

    def test_conservative_extraction(self):
        for q in ('最后的摘要要求如下\n不超过100字', '最终整条回复要求：\n不超过100字', '第三小节要求\n不超过100字', '示例要求如下\n不超过100字', '引用“不超过600字”', '> 不超过600字', '不超过600字，摘要100字', '最终回复总共600字', '每段600字', '约600字', '问题\n不超过600字\n又说不超过700字', '```\n不超过600字\n```'):
            self.assertEqual(length.extract_constraint(q), [], q)
        self.assertEqual(length.extract_constraint('问题\n不超过600字')[0]["limit"], 600)
        self.assertEqual(length.extract_constraint("请回答如何生成摘要\n每位完整回答不超过600字")[0]["limit"], 600)
        self.assertEqual(length.extract_constraint('600字符以内')[0]["metric"], 'characters')
        self.assertEqual(length.extract_constraint('不超过30英文词')[0]["metric"], 'words')

    def test_invalid_constraints(self):
        for c in ({}, {"kind":"hard","limit":True,"scope":"answer","metric":"mixed","when":"final"}):
            with self.assertRaises(ValueError):
                length.normalize_constraints(c)

if __name__ == "__main__":
    unittest.main()
