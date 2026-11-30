Follow this plan to convert this old VB.NET application to a modern Python with PyQt6 UI.

Commit each step individually and with a descriptive commit message.

Use the project in D:\sources\ChumpEditor as a reference on how the project shuold be structure with regads to tests, distribution, assets, installer.

Step 1
- Separate the GUI from the actual algorithm logic.
- Rewrite the GUI in PyQt6
- Remove old VB.NET project entirely.
- Write proper .gitignore and .gitattributes specific to python related things and drop the VB.NET/Visual Studio specifics.
- Settings should be stored in %AppData%\CDPExplorer\settings.json

Step 2
- Make CLI version app as well
- The CLI app should accept an input cdp file and have options to specify where to extract individual cdp assets or just save a csv with the cdp file contents. For example, running "CDPExplorerCLI test.cdp --output D:\temp --details d:\temp\test.csv --kuids d:\temp\kuid_list.txt" will extract all individual assets to cdp files as the GUI does and list the content table in the specified csv file and the kuid list in kuid_list.txt. If --details or --kuids is missing a parameter, the output should be at stdout. If --output is missing, the output should be in the same directory as the opened cdp file. Example test files are located in tests/test_files

Step 3
- Implement unit tests for opening the cdp files. Example test files are located in tests/test_files.

Step 4
- Make a build.py script like the one in D:\sources\ChumpEditor to create the distribution images

Step 5
- Make wix installer as we did in D:\sources\ChumpEditor\installer for Windows that will install both CLI and GUI versions
- Support same version upgrades
- Install the app for the local user in %LocalAppData% requiring no administrative priviledges.

Step 6
- Create a release.yml file to autobuild in github both the portable version, installer, linux and mac images as done int D:\sources\ChumpEditor\.github\workflows
- Create a ci.yml file to run unit tests on each open pull request as done int D:\sources\ChumpEditor\.github\workflows

Step 7
- Update README.md to state exactly how the app can be started in GUI or CLI mode with all CLI options and examples, built, packaged and unit tested after all these changes.
