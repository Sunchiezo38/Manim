from unittest import TestCase
from lisikha.sql_statements import statements


class StatementTests(TestCase):
    def test_string(self):
        self.assertEqual(statements("SELECT 'A;B'; SELECT 2;"), ["SELECT 'A;B'", "SELECT 2"])

    def test_dollar_and_nested_comment(self):
        block = 'DO $code$ BEGIN PERFORM 1; END $code$'
        self.assertEqual(statements(block + '; /* a; /* b */ c */'), [block])

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            statements("SELECT 'unfinished")
