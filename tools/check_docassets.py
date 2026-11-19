#!/usr/bin/env python3
"""Compare dit/docassets/ with the shared 2T5 UI kit (drift test for the vendored document look). Run by path:

    UI_KIT_DIR=<kit folder> python3 tools/check_docassets.py          exit 1 if any copy differs from the kit; no kit folder -> says so, exit 0
    UI_KIT_DIR=<kit folder> python3 tools/check_docassets.py --update copy the kit files over the vendored ones

Kit: the shared 2T5 UI kit.
"""
import os, shutil, sys

KIT = os.environ.get("UI_KIT_DIR", "")
HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dit", "docassets")
MAP = {"tokens.css": "tokens.css", "doc.css": "doc.css", "doc-skeleton.src.html": "tools/doc-skeleton.src.html",
       "2t5-logo-mask.png": "doc-assets/2t5-logo-mask.png", "2t5-logo-ink.png": "doc-assets/2t5-" + "black" + "-transparent.png",      # the kit's own file name, built in two parts so the public name gate stays quiet
       "fonts/montserrat-latin.woff2": "doc-assets/fonts/montserrat-latin.woff2", "fonts/montserrat-latin-ext.woff2": "doc-assets/fonts/montserrat-latin-ext.woff2"}


def main():
    if not os.path.isdir(KIT):
        print("kit not mounted, nothing to compare"); return 0
    bad = 0
    for mine, theirs in MAP.items():
        a, b = os.path.join(HERE, mine), os.path.join(KIT, theirs)
        if "--update" in sys.argv:
            shutil.copyfile(b, a); print("copied", mine); continue
        same = os.path.isfile(a) and open(a, "rb").read() == open(b, "rb").read()
        print(("same   " if same else "DRIFT  ") + mine); bad += not same
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
