# Bansab Ventures — Testing Evidence

## 1. Overview

Testing was conducted to evaluate the functionality, reliability, data integrity and access control of the Bansab Ventures Inventory and Sales Management System. Both the command-line interface (CLI) and graphical user interface (GUI) were tested.

## 2. Testing Environment

- Operating system: Microsoft Windows
- Programming language: Python
- Development environment: Visual Studio Code
- Graphical interface: Tkinter
- Automated testing framework: Python unittest
- Data storage: JSON

Fictional inventory records and test accounts were used during testing.

## 3. Manual Testing

| Test scenario | Recorded result |
|---|---|
| Administrator registration and login | Passed |
| Salesperson authentication | Passed |
| Adding new phones | Passed |
| Duplicate IMEI prevention | Passed |
| Searching inventory | Passed |
| Editing available phones | Passed |
| Deleting available phones | Passed |
| Protection against deleting sold phones | Passed |
| Recording sales | Passed |
| Duplicate sale prevention | Passed |
| Automatic stock updates | Passed |
| Daily, monthly and yearly reporting | Passed |
| Gross profit calculation | Passed |
| Role-based access restrictions | Passed |
| Password reset | Passed |
| Account deactivation and reactivation | Passed |
| Invalid input handling | Passed |
| Data persistence | Passed |
| Backup creation and validation | Passed |
| Backup recovery | Passed |
| Legacy inventory migration | Passed |

## 4. Automated Testing

The automated test suites were executed using the following command:

`py -m unittest discover -s tests -v`

### Test Results

| Test suite | Total | Passed | Failed | Skipped |
|---|---:|---:|---:|---:|
| CLI | 16 | 16 | 0 | 0 |
| GUI | 11 | 11 | 0 | 0 |
| Business services | 34 | 34 | 0 | 0 |
| Data storage | 24 | 23 | 0 | 1 |
| **Total** | **85** | **84** | **0** | **1** |

### Execution Summary

- Total tests: 85
- Successful tests: 84
- Failures: 0
- Errors: 0
- Skipped tests: 1
- Execution time: 103.468 seconds

Final terminal result:

`OK (skipped=1)`

## 5. Testing Limitations

One automated test was skipped because symbolic link creation was unavailable in the Windows testing environment.

The dedicated migration and interface-parity test suites were not included in this automated test run. However, migration and shared data behaviour were examined through manual testing.

Native macOS testing and physical hardware power-loss testing have not been performed.

Further acceptance testing is recommended before introducing live business records.

## 6. Conclusion

The recorded manual and automated testing results demonstrate that the tested application features operated successfully within the Windows testing environment.

The automated test run completed without failures or errors. These results provide evidence of functional reliability within the tested scenarios but do not guarantee that the application is free from defects.

Testing evidence should be updated whenever significant application changes are introduced.