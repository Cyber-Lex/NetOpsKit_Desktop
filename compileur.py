"""Obfusque puis compile NetOpsKit en un seul .exe (à lancer sous Windows)"""
import subprocess
import sys

MAIN = "main.py"


def main():
    from pyarmor.pyarmor import main as pyarmor_main
    pyarmor_main(["obfuscate", "--advanced", "2", "--restrict", "3", "--recursive", MAIN])
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--clean", "--name=NetOpsKit",
        "--add-data", "resources;resources",  # Point-virgule : syntaxe de Windows
        "--hidden-import=winreg",
        "--hidden-import=keyring.backends.Windows", "--copy-metadata=keyring",  # Sans elles, keyring ne trouve pas le coffre-fort
        "--icon=resources/logo/Icon_netopskit.ico", MAIN,
    ], check=True)
    print("Compilation réussie : ./dist/NetOpsKit.exe")


if __name__ == "__main__":
    main()
