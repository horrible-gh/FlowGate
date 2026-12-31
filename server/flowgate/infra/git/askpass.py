"""Answers git's credential prompt for one git call (``GIT_ASKPASS``, run by ``askpass.sh`` / ``askpass.bat``).

The user name and the secret come from the environment of that git child process only; nothing is written anywhere.
"""
import os
import sys

prompt = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
key = "FLOWGATE_GIT_ASK_USER" if "username" in prompt else "FLOWGATE_GIT_ASK_PASS"
sys.stdout.write(os.environ.get(key, "") + "\n")
