Runs an OSU Sociology faculty-candidate vote end to end through Qualtrics, counts it by the
rule the faculty adopted, and seals a record anyone can verify afterwards.

## Which file do I want?

| Your computer | Download |
|---|---|
| Mac with Apple silicon (M1 and later) | `FacultyVote-<version>-macos-arm64.dmg` |
| Mac with an Intel processor | `FacultyVote-<version>-macos-x86_64.dmg` |
| Windows | `FacultyVote-<version>-windows-x86_64-setup.exe` |
| Windows, without installing anything | `…-windows-x86_64-portable.zip` |

On a Mac, the Apple menu › About This Mac says which chip you have.

## Getting started

`Faculty Vote Quick Guide.html` is the one-page guide: beside the program in the `.dmg`, in
the Windows Start menu, and in the portable zip. In the program, every tab has **Guide me
through this tab**, and the guide opens by itself on each tab until you turn it off.

## Installing

**macOS.** Open the `.dmg` and drag "Faculty Vote" into Applications (macOS 11 or later on Apple
silicon; 10.13 or later on Intel). The program is signed
with the author's Apple Developer ID and notarised by Apple, so macOS asks only once whether
to open an application downloaded from the internet. Click Open.

**Windows.** Run the setup program. It installs for you alone and needs no administrator
rights. The program is not code-signed, so Windows shows **"Windows protected your PC"** the
first time: click **More info**, then **Run anyway**. A computer with Smart App Control
switched on will refuse it outright; use the portable zip on another machine, or ask IT.

## Checking your download

Every file's SHA-256 is in `SHA256SUMS`.

```
shasum -a 256 -c SHA256SUMS      # macOS
sha256sum -c SHA256SUMS          # Linux, or Git Bash on Windows
```

Each installer also carries a signed record of where it was built: this repository's
workflow, from the tagged commit. With the GitHub command-line tool:

```
gh attestation verify FacultyVote-<version>-macos-arm64.dmg -R sinafala/faculty-vote
```

## Removing it

If the Qualtrics keys were kept on the computer, click **Forget them…** on the Start tab
first: removing the program leaves them in the Keychain or the Credential Manager.

**macOS:** drag the program from Applications to the Trash, and delete
`~/Library/Application Support/BallotApp` if you want its remembered settings gone too.

**Windows:** Settings › Apps › Faculty Vote › Uninstall. The uninstaller also removes
`%APPDATA%\BallotApp`.

Neither touches the folders of votes you have run. Those are records; they stay where they
were put.
