"""
py2app build configuration for Internet Monitor.
Run:  python setup.py py2app
"""

from setuptools import setup

APP        = ["internet_monitor.py"]
APP_NAME   = "Internet Monitor"
IDENTIFIER = "com.local.internetmonitor"
VERSION    = "2.0.0"

OPTIONS = {
    "argv_emulation": False,
    "plist": {
        "CFBundleName":               APP_NAME,
        "CFBundleDisplayName":        APP_NAME,
        "CFBundleIdentifier":         IDENTIFIER,
        "CFBundleVersion":            VERSION,
        "CFBundleShortVersionString": VERSION,
        "NSHumanReadableCopyright":   f"© 2025 {APP_NAME}",
        # Hide from Dock — menu-bar only app
        "LSUIElement": True,
        # Notification permissions
        "NSUserNotificationAlertStyle": "alert",
    },
    "packages": ["rumps"],
    "includes": [
        "socket", "threading", "time", "json", "re",
        "urllib", "urllib.request", "urllib.error",
        "subprocess", "plistlib", "datetime", "pathlib",
    ],
    "excludes": ["tkinter", "matplotlib", "numpy"],
}

setup(
    app=APP,
    name=APP_NAME,
    version=VERSION,
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
