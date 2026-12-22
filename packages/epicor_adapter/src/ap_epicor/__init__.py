"""ap_epicor: the Epicor Kinetic AP adapter.

Implements ap_core's ErpAdapter port: live lookups (Person A, #8, #13) and the AP invoice
writes for the three import types, non-PO, non-PO with tax and PO with or without tax
(Person B, #6, #9-#12, #17-#19; Person A, #16, #20).

Every module names its owner and the task that fills it. Until then its functions raise
NotImplementedError with that task number.
"""

__version__ = "0.1.0"
