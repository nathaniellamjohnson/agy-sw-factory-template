import unittest

from src.sample.greeter import greet


class GreeterTest(unittest.TestCase):
    def test_greet_named(self) -> None:
        self.assertEqual(greet("Antigravity"), "Hello, Antigravity!")

    def test_greet_blank_defaults_to_world(self) -> None:
        self.assertEqual(greet("   "), "Hello, world!")


if __name__ == "__main__":
    unittest.main()
