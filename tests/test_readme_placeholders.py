from educosys_claude.tasks.executor import _readme_looks_like_template


def test_detects_generic_readme_template():
    blob = """# Project Title
## Introduction
- Feature 1: Description of feature 1.
- Feature 2: Description of feature 2.
## Installation
1. Step 1: Description of step 1.
## License
see the [LICENSE](link_to_license) file for details.
"""
    assert _readme_looks_like_template(blob)


def test_allows_real_ios_readme():
    blob = """## How to Build and Run This iOS App Locally
Open DebuggingChallenge.xcodeproj in Xcode. Select a simulator and press Cmd+R.
"""
    assert not _readme_looks_like_template(blob)