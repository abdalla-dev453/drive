"""Compatibility entry point; PAPER is the only operational bot mode in v1."""

from deriv_ai_bot.runner import main

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Deriv AI bot")
    parser.add_argument("mode", choices=("paper", "dashboard"), nargs="?", default="paper")
    main(parser.parse_args().mode)
