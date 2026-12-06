"""The iPad shell's app icon (issue 82): one 1024 px opaque PNG in the target's asset catalog."""

import json
from pathlib import Path

from PIL import Image

IOS = Path(__file__).resolve().parents[2] / "ios"
APPICON = IOS / "InkPad" / "Assets.xcassets" / "AppIcon.appiconset"


def test_app_icon_is_a_single_1024_opaque_png() -> None:
    contents = json.loads((APPICON / "Contents.json").read_text())
    assert contents["images"] == [
        {"filename": "AppIcon.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}
    ]
    image = Image.open(APPICON / "AppIcon.png")
    assert image.format == "PNG"
    assert image.size == (1024, 1024)
    assert image.mode == "RGB"  # no alpha: iOS fills transparency with black


def test_shell_target_builds_the_asset_catalog_as_its_app_icon() -> None:
    project = (IOS / "InkPad.xcodeproj" / "project.pbxproj").read_text()
    assert "Assets.xcassets in Resources" in project
    assert project.count("ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;") == 2  # Debug and Release
