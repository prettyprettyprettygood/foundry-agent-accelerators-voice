"""Test users for demos, the same for every scenario. Whoever has the Tester role picks one on the start page and then
sees and does what that person can.

They have no password and can't sign in, and they only exist in demo mode. Change them or add your own.
"""

from core.people import ADMIN, ASSOCIATE, SUPERVISOR
from core.team import Member

TEAM = [
    Member("alex", "Alex Wilber", (ASSOCIATE,),
           "Takes over from the assistant and works through the open requests. Call the assistant, ask for a person, "
           "and answer as Alex."),
    Member("miriam", "Miriam Graham", (SUPERVISOR,),
           "Follows live calls, takes them over, allows exceptions and sets what the assistant may do. Lower a limit, "
           "then call and ask for more than that."),
    Member("irvin", "Irvin Sayers", (ADMIN,),
           "Looks after the customers and their records, and sees every call in numbers. Add a customer with a code, "
           "then call as that customer."),
    Member("patti", "Patti Fernandez", (),
           "Can call like everybody else, but has no role here. Open the desk to see what she gets instead."),
]
