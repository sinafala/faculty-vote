"""The one place the program's version and authorship are written.

tools/build_installer.py puts the version in the installers' names and in the Mac bundle's
Info.plist, and checks that pyproject.toml agrees. Three numbers only: macOS takes no more in
CFBundleVersion.

The program's About box is made from the authorship settings below, and test_authorship.py
checks that pyproject.toml, CITATION.cff, NOTICE, LICENSE.md, README.md and the Windows
installer say the same.
"""
__version__ = "3.0.2"
APP_NAME = "Faculty Vote"          # the Mac bundle and the Windows program
SLUG = "FacultyVote"               # file names, the Windows install folder

AUTHOR = "Samuel J. Clark"
PUBLISHER = AUTHOR                 # the Windows installer's publisher
AUTHOR_EMAIL = "work@samclark.net"
ORCID = "0000-0002-4929-6231"
AFFILIATION = "Department of Sociology, The Ohio State University"
REPOSITORY = "https://github.com/sinafala/faculty-vote"
LICENCE = "PolyForm Noncommercial License 1.0.0"
AI_ASSISTANCE = ("Developed with the assistance of Claude (Anthropic) as a research assistant; "
                 "every software development decision is the author's, and the author reviewed "
                 "everything it produced.")


def about_text():
    """What the program's About box says."""
    return (f"{APP_NAME} {__version__}\n\n"
            f"{AUTHOR}: author, maintainer and copyright holder.\n"
            f"{AFFILIATION}\n"
            f"ORCID {ORCID} · {AUTHOR_EMAIL}\n\n"
            f"{AI_ASSISTANCE}\n\n"
            f"Licensed under the {LICENCE}: free for non-commercial use, with credit.\n"
            f"{REPOSITORY}")
