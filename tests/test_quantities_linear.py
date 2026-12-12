"""금액 찾기(`quantities._amount_spans`)가 원래 정규식 `_AMOUNT`와 같은 결과를 선형 시간에 내는지.

원래 정규식은 '원'이 뒤따르지 않는 숫자 많은 조각에서 지수 시간이 걸린다(사업안내 p3 목차·값 표를 줄로 읽은 조각).
"""
import random
import time
import unittest

from rulekit._vendor import quantities as Q

ALPHABET = list("0123456789") + list("0019,,..") + [" ", " ", "\n", "\t", "　"] + list("만천백십억조") + ["원", "원", "x", "-", "가"]


def _old(text):
    return [(m.start(1), m.end(1), m.end()) for m in Q._AMOUNT.finditer(text)]


def _new(text):
    return list(Q._amount_spans(text))


def _find_old(text):
    saved = Q._amount_spans
    Q._amount_spans = _old
    try:
        return Q.find_quantities(text)
    finally:
        Q._amount_spans = saved


class AmountSpansTest(unittest.TestCase):
    def test_same_as_regex_on_random_text(self):
        rnd = random.Random(20261212)
        for n in range(30000):
            text = "".join(rnd.choice(ALPHABET) for _ in range(rnd.randint(0, 13)))
            self.assertEqual(_new(text), _old(text), repr(text))

    def test_same_as_regex_on_amount_examples(self):
        for text in ("2,470,000원", "247만원", "395만 2천원", "1억 3,500만 원", "30만 원", "-100원", "100-200원",
                     "1,0000원", "1,000.5원", "12.5만원", "1 2 3원", "선정기준액 820,556 1,343,773원", "2천만원과 3백만원",
                     "원", "1원2원", "1.원", ".5원", "만원", "1만 천원", "3,04원", "1,2345,678원"):
            self.assertEqual(_new(text), _old(text), text)
            self.assertEqual(Q.find_quantities(text), _find_old(text), text)

    def test_find_quantities_unchanged_on_random_sentences(self):
        rnd = random.Random(7)
        words = ["2,470,000원", "247만원", "395만 2천원", "20%", "100분의 20", "만 65세", "30일 이내", "3개월", "2인 가구",
                 "2026. 1. 1.", "매월 25일", "이상", "미만", "-", "1", "12", "1,000", " ", "\n", "원", "만", "천", "가구"]
        for _ in range(5000):
            text = "".join(rnd.choice(words) for _ in range(rnd.randint(1, 6)))
            self.assertEqual(Q.find_quantities(text), _find_old(text), repr(text))

    def test_numbers_without_won_are_fast(self):
        rows = "\n".join(" ".join(f"{rnd:,}" for rnd in range(408_381_042 + i, 408_381_042 + i + 5)) for i in range(40))
        for text in ("400\n" * 200, rows, "1 " * 2000, rows + "\n원", "1" * 5000 + "원"):
            t = time.perf_counter()
            Q.find_quantities(text)
            self.assertLess(time.perf_counter() - t, 2.0)
            if len(text) < 60:
                self.assertEqual(_new(text), _old(text))


if __name__ == "__main__":
    unittest.main()
