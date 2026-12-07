#!/usr/bin/env python3
"""
test_authorship.py — the authors, licence and repository are stated the same way everywhere.

version.py holds them once. This checks that pyproject.toml, CITATION.cff, NOTICE, LICENSE.md,
README.md, the Windows installer, the secrets script and the program's About box all agree
with it, and that the author's sign-in address (as opposed to his contact address) appears in
no file at all.

    python3 test_authorship.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import version as V

PASSED = FAILED = 0
HERE = os.path.dirname(os.path.abspath(__file__))
SLUG = V.REPOSITORY.split("github.com/")[1]
SIGN_IN_ADDRESS = "sam" + "@" + "samclark.net"     # split so this file does not contain it


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return fh.read()


def flat(text):
    """Text with every run of white space made one space, so wrapped lines still match."""
    return re.sub(r"\s+", " ", text)


def main():
    import textout
    textout.utf8()
    print("\npyproject.toml")
    py = read("pyproject.toml")
    person = f'{{ name = "{V.AUTHOR}", email = "{V.AUTHOR_EMAIL}" }}'
    check("the author is named, with the contact address",
          re.search(r"^authors = \[" + re.escape(person) + r"\]", py, re.MULTILINE))
    check("so is the maintainer",
          re.search(r"^maintainers = \[" + re.escape(person) + r"\]", py, re.MULTILINE))
    check("the licence is PolyForm Noncommercial",
          '\nlicense = "PolyForm-Noncommercial-1.0.0"' in py)
    check("the version agrees with version.py", f'\nversion = "{V.__version__}"' in py)

    print("\nCITATION.cff")
    cff = read("CITATION.cff")
    given, family = V.AUTHOR.rsplit(" ", 1)
    check("the author's names", f"family-names: {family}" in cff
          and f"given-names: {given}" in cff)
    check("the contact address", f"email: {V.AUTHOR_EMAIL}" in cff)
    check("the ORCID", f"orcid.org/{V.ORCID}" in cff)
    check("the affiliation", V.AFFILIATION in cff)
    check("the version", f'version: "{V.__version__}"' in cff)
    check("the licence", "license: PolyForm-Noncommercial-1.0.0" in cff)
    check("the repository", f'repository-code: "{V.REPOSITORY}"' in cff)
    check("the AI assistance is acknowledged in the message", V.AI_ASSISTANCE in cff)

    print("\nNOTICE and LICENSE.md")
    notice = read("NOTICE")
    check("NOTICE gives the copyright with the ORCID",
          f"Copyright (c) 2026 {V.AUTHOR}" in notice and V.ORCID in notice)
    check("NOTICE names the licence and the contact for others",
          V.LICENCE in notice and V.AUTHOR_EMAIL in notice)
    check("NOTICE names the repository", V.REPOSITORY in notice)
    lic = read("LICENSE.md")
    check("LICENSE.md gives the copyright and the contact",
          f"Copyright (c) 2026 {V.AUTHOR}" in lic and V.AUTHOR_EMAIL in lic)
    check("the licence's full text is present",
          read("LICENSES/PolyForm-Noncommercial-1.0.0.md").startswith(
              "# PolyForm Noncommercial License 1.0.0"))

    print("\nREADME.md")
    readme = read("README.md")
    m = re.search(r"^## Authors and contributors\n(.*?)(?=^## |\Z)", readme,
                  re.MULTILINE | re.DOTALL)
    section = flat(m.group(1)) if m else ""
    check("it has an Authors and contributors section", bool(m))
    check("the author, with his roles",
          V.AUTHOR in section and "author, maintainer, copyright holder" in section)
    check("his affiliation, ORCID and contact address",
          V.AFFILIATION in section and V.ORCID in section and V.AUTHOR_EMAIL in section)
    check("the roles are said to be R's", "R's (`aut`, `cre`, `cph`)" in section)
    check("the AI assistance is acknowledged", V.AI_ASSISTANCE in section)

    print("\nThe installer, the secrets script and the program")
    iss = read("packaging/windows/facultyvote.iss")
    check("the Windows installer's publisher", f"\nAppPublisher={V.PUBLISHER}\n" in iss)
    check("the Windows installer's web address", f"\nAppPublisherURL={V.REPOSITORY}\n" in iss)
    check("the secrets script stores into this repository",
          f'REPO="${{REPO:-{SLUG}}}"' in read("tools/apple_secrets.sh"))
    about = V.about_text()
    check("the About box names the author, version and licence",
          V.AUTHOR in about and V.__version__ in about and V.LICENCE in about)
    check("the About box gives the ORCID and contact address",
          V.ORCID in about and V.AUTHOR_EMAIL in about)
    check("the About box acknowledges the AI assistance", V.AI_ASSISTANCE in about)

    print("\nEverywhere")
    found = []
    for base, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in (".git", "build", "dist", "__pycache__")]
        for f in files:
            path = os.path.join(base, f)
            try:
                with open(path, encoding="utf-8") as fh:
                    if SIGN_IN_ADDRESS in fh.read():
                        found.append(os.path.relpath(path, HERE))
            except (UnicodeDecodeError, OSError):
                pass                                  # a binary file
    check("the sign-in address appears in no file", not found, ", ".join(found))

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
