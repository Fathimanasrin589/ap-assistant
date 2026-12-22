"""AP invoice writes into Epicor, one module per step of the import sequence.

| Step | Module | Owner, task |
|---|---|---|
| 1. Create or open the AP group; unlock | batch.py | Person B, #10 |
| 2. Invoice header | header.py | Person B, #11 |
| 3a. Non-PO lines (LineType M) and GL override | lines_misc.py | Person B, #12 |
| 3b. PO receipt lines (LineType R) | lines_receipt.py | Person A, #16 |
| 4. Tax rows | tax.py | Person B, #17 |
| 5. Verify with GetByID: variance 0.00 | verify.py | Person B, #18 |
| 6. Attach the PDF | attach.py | Person A, #20 |
| 7. UnlockGroup, in finally | batch.py | Person B, #10 |
"""
