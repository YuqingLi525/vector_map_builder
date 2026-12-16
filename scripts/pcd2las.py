#!/usr/bin/env python
"""Convert a binary PCD file to LAS using the editor's converter."""

import argparse

from backend.app.converters import PcdParseError, pcd_to_las


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        stats = pcd_to_las(args.input, args.output)
    except (OSError, PcdParseError, ValueError, RuntimeError) as error:
        parser.exit(1, f"转换失败：{error}\n")
    print(f"PCD → LAS：{stats['points']} 点 → {args.output}")


if __name__ == "__main__":
    main()
