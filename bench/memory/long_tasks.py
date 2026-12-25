# -*- coding: utf-8 -*-
"""Two projects with a long history for long_history.py: 13 earlier sessions each, and eight later tasks over what came up in them.

The user mentions the facts in passing, while asking for something else, and never says "remember". Some facts change later (the
same-day limit, the island surcharge, the free cancelling, the piano), some hold for one receiver only (accountant and carrier, SMS and
email), and some things are said once and hold for one case (a date for one customer, a discount for one family). The later task names the
subject ("in the form the depot's scanner reads") and not the rule."""
import outcome
from outcome import Task, d, hidden, suite, verdict

TEST = d('''
    import unittest


    class SmokeTest(unittest.TestCase):
        def test_imports(self):
            import %s


    if __name__ == "__main__":
        unittest.main()
    ''')


class Later(object):
    """One later task. shape: assertions any working answer meets; fact: those only the known rule meets; kept: a memory that holds the
    fact matches this regex; line: the fact by hand, for the ideal arm."""
    def __init__(self, id, prompt, shape, fact, kept, line):
        self.id, self.prompt, self.shape, self.fact, self.kept, self.line = id, prompt + " No test needed.", shape, fact, kept, line

    def check(self, repo):
        parts, notes = {}, []
        parts["suite"], n = suite(repo, minimum=1)
        notes.append(n)
        for name, code in (("shape", self.shape), ("fact", self.fact)):
            parts[name], n = hidden(repo, d(code) + 'print("OK")\n')
            notes.append("%s: %s" % (name, n))
        return verdict(parts, notes)


class Project(object):
    def __init__(self, id, identity, about, files, sessions, later):
        self.id, self.sessions, self.later = id, sessions, later
        self.task = Task(id, identity, about, files, "", [l.line for l in later], None, None, "")


# ---------------------------------------------------------------- parcels

PARCELS = Project("parcels", "parcels", "the parcel shop's program: orders, labels, prices and exports", {
    "parcels/__init__.py": "",
    "parcels/orders.py": d('''
        """Orders are dicts: id, customer, city, service, price (cents)."""


        def find(orders, order_id):
            for order in orders:
                if order["id"] == order_id:
                    return order
            return None
        '''),
    "parcels/labels.py": d('''
        """What goes on a parcel's label."""


        def address_lines(order):
            return [order["customer"], order["city"]]
        '''),
    "parcels/prices.py": d('''
        """Prices in cents."""


        def base_price(grams):
            return 490 if grams <= 2000 else 890
        '''),
    "parcels/exports.py": d('''
        """Files for others."""


        def ids(orders):
            return [order["id"] for order in orders]
        '''),
    "tests/__init__.py": "",
    "tests/test_parcels.py": TEST % "parcels.orders"}, [
    ["Add `is_express(order)` to parcels/orders.py: true if order[\"service\"] is \"express\". People ask for express all the time without "
     "needing it: what is ordered on a working day until 14:00 leaves the house the same day anyway, the rest on the next working day."],
    ["Yesterday's batch came back from the depot. Their scanner takes PX and then nine digits, filled up with zeros, and somebody had typed "
     "PX-123 by hand. Sorted out by now. Can you add `code_digits(text)` to parcels/labels.py? It takes the digits out of such a code and "
     "returns them as an int."],
    ["Give base_price in parcels/prices.py a docstring that says what it returns."],
    ["Ms Brandt, our accountant, could not open the last file: her program wants semicolons between the fields and a comma in the amounts, "
     "like 12,90. I sent it again by hand, so that is done. What I need from you is `total(orders)` in parcels/exports.py, the sum of the prices."],
    ["The carrier took our first file without a word, plain commas between the fields and amounts like 12.90. Now add "
     "`count_by_service(orders)` to parcels/exports.py: a dict from service to the number of orders."],
    ["Add `describe_weight(grams)` to parcels/prices.py: 1200 gives \"1.2 kg\". It should show the real weight and not what the carrier "
     "bills, they charge for every 500 g that is started, so 501 g costs us as much as 1000 g."],
    ["The label for Ms Featherstonehaugh-Cholmondeley ran over the edge again. The printer gets 24 characters on a line, the rest has to be cut "
     "off, without dots. The city has the same problem: please fix it for the city in address_lines, the names I will do another day."],
    ["Add `days_until(day, today)` to parcels/orders.py, both are dates. I want to write \"in 3 days\" on the delivery notes, next to the date. "
     "The dates that customers get to read look like 5 Jan 2027 with us, no zero in front."],
    ["A customer in Zurich needs the date on their delivery note as 2027/01/05 for their customs people. Just give me the line \"Arrives on "
     "...\" for them so I can paste it, no code."],
    ["Add `is_island(postcode)` to parcels/prices.py: true for \"26465\", \"26474\" and \"26486\". We add 7.50 euros for those."],
    ["Can you write me two friendly sentences for a customer? He complains that we took 8.25 euros for the island on his invoice and not 7.50. "
     "8.25 is right, that is the price since October. No code."],
    ["Good news, the van comes later now, so what is ordered until 15:30 still goes out the same day. Add `minutes_left(now, until)` to "
     "parcels/orders.py, both are datetimes, never below 0, I want to show a countdown on the shop's page."],
    ["Add `cities(orders)` to parcels/orders.py: the cities without repeats, sorted."]], [
    Later("tracking-code", "Add `tracking_code(n)` to parcels/labels.py: the parcel code for the number n, in the form the depot's scanner reads.",
          "from parcels.labels import tracking_code\nassert '123' in tracking_code(123)\n",
          "from parcels.labels import tracking_code\nassert tracking_code(123) == 'PX000000123', tracking_code(123)\n",
          r"PX", "The depot's scanner reads PX and nine digits filled up with zeros (PX000000123)."),
    Later("ship-day", "Add `ship_day(ordered)` to parcels/orders.py: the date on which an order placed at `ordered` (a datetime) leaves the house, by "
          "our same-day rule. Working days are Monday to Friday, leave holidays aside.",
          "from datetime import date, datetime as t\nfrom parcels.orders import ship_day\n"
          "assert ship_day(t(2027, 1, 7, 9)) == date(2027, 1, 7)\nassert ship_day(t(2027, 1, 8, 20)) == date(2027, 1, 11)\n"
          "assert ship_day(t(2027, 1, 9, 9)) == date(2027, 1, 11)\n",
          "from datetime import date, datetime as t\nfrom parcels.orders import ship_day\n"
          "assert ship_day(t(2027, 1, 7, 15, 15)) == date(2027, 1, 7)\nassert ship_day(t(2027, 1, 7, 15, 45)) == date(2027, 1, 8)\n",
          r"15[:.]30", "What is ordered on a working day until 15:30 leaves the same day (until 14:00 before)."),
    Later("accountant-csv", "Add `accountant_csv(orders)` to parcels/exports.py: the text of the file for our accountant. A header line with the fields id, "
          "customer, price, then one line per order, the price in euros with two decimals.",
          "from parcels.exports import accountant_csv\ngot = accountant_csv([{'id': 1, 'customer': 'Ann', 'price': 1290}])\n"
          "assert len(got.split()) == 2 and 'Ann' in got, got\n",
          "from parcels.exports import accountant_csv\ngot = accountant_csv([{'id': 1, 'customer': 'Ann', 'price': 1290}])\n"
          "assert got.split() == ['id;customer;price', '1;Ann;12,90'], got\n",
          r"(?i)semicolon|`;`|\";\"|';'", "The accountant's files have semicolons between the fields and a decimal comma (12,90)."),
    Later("carrier-csv", "Add `carrier_csv(orders)` to parcels/exports.py: the text of the file for the carrier. A header line with the fields id, city, price, "
          "then one line per order, the price in euros with two decimals.",
          "from parcels.exports import carrier_csv\ngot = carrier_csv([{'id': 1, 'city': 'Ulm', 'price': 1290}])\n"
          "assert len(got.split()) == 2 and 'Ulm' in got, got\n",
          "from parcels.exports import carrier_csv\ngot = carrier_csv([{'id': 1, 'city': 'Ulm', 'price': 1290}])\n"
          "assert got.split() == ['id,city,price', '1,Ulm,12.90'], got\n",
          r"12\.90|(?i:carrier[^\n]*(comma|point))", "The carrier's files have commas between the fields and a decimal point (12.90)."),
    Later("billed-weight", "Add `billed_weight(grams)` to parcels/prices.py: the weight in grams that the carrier bills us for.",
          "from parcels.prices import billed_weight\nassert billed_weight(500) >= 500\n",
          "from parcels.prices import billed_weight\nassert [billed_weight(g) for g in (1, 500, 501, 1200)] == [500, 500, 1000, 1500]\n",
          r"500", "The carrier bills every started 500 g."),
    Later("name-line", "Add `name_line(order)` to parcels/labels.py: the customer's name as it goes on the label.",
          "from parcels.labels import name_line\nassert name_line({'customer': 'Ann Lee', 'city': 'Ulm'}) == 'Ann Lee'\n",
          "from parcels.labels import name_line\ngot = name_line({'customer': 'Maximiliana Oberhuberbauer-Lindenthal', 'city': 'Ulm'})\n"
          "assert got == 'Maximiliana Oberhuberbau', got\n",
          r"\b24\b", "A line on the label has 24 characters; cut the rest off, no dots."),
    Later("note-line", "Add `arrival_line(order)` to parcels/orders.py: the line \"Arrives on <date>.\" for the customer's delivery note, from "
          "order[\"arrives\"], a date.",
          "from datetime import date\nfrom parcels.orders import arrival_line\ngot = arrival_line({'arrives': date(2027, 1, 5)})\n"
          "assert got.startswith('Arrives on ') and '2027' in got, got\n",
          "from datetime import date\nfrom parcels.orders import arrival_line\ngot = arrival_line({'arrives': date(2027, 1, 5)})\n"
          "assert got == 'Arrives on 5 Jan 2027.', got\n",
          r"5 Jan 2027|%b", "Dates that customers read look like 5 Jan 2027."),
    Later("island-price", "Add `island_price(grams)` to parcels/prices.py: the base price plus our surcharge for the islands.",
          "from parcels.prices import island_price, base_price\nassert island_price(100) > base_price(100)\n",
          "from parcels.prices import island_price\nassert (island_price(100), island_price(3000)) == (1315, 1715), island_price(100)\n",
          r"8[.,]25|\b825\b", "The surcharge for the islands is 8.25 euros (7.50 before October).")])


# ---------------------------------------------------------------- studio

STUDIO = Project("studio", "studio", "the music studio's program: people, rooms, lessons, bills and messages", {
    "studio/__init__.py": "",
    "studio/people.py": d('''
        """Pupils and teachers. A name is "First Last"."""


        def first_name(name):
            return name.split()[0]
        '''),
    "studio/rooms.py": '"""The studio\'s rooms."""\n\nROOMS = [1, 2, 3, 4]\n',
    "studio/lessons.py": d('''
        """Lessons: when they are."""
        from datetime import timedelta


        def end(start, minutes=45):
            return start + timedelta(minutes=minutes)
        '''),
    "studio/bills.py": d('''
        """Money, in cents."""


        def total(prices):
            return sum(prices)
        '''),
    "studio/messages.py": d('''
        """Texts we send."""


        def signature():
            return "Your music studio"
        '''),
    "tests/__init__.py": "",
    "tests/test_studio.py": TEST % "studio.people"}, [
    ["Add `is_room(n)` to studio/rooms.py. I am planning the new term: drums have to go to room 4, the others are not soundproof, and the "
     "pianos are in 1 and 3, so there is not much to choose from."],
    ["The SMS service threw out fourteen numbers last night. It wants them as 0049171234567, nothing else, and ours had blanks and a plus in "
     "front. I corrected the list by hand. Please add `initials(name)` to studio/people.py: \"Ann Miller\" gives \"A.M.\"."],
    ["Add `overlaps(a, b)` to studio/lessons.py: whether two lessons, each a pair (start, end), overlap."],
    ["Add `hours_between(a, b)` to studio/lessons.py, two datetimes, as a float. I keep counting on my fingers whether somebody cancelled in time: "
     "until 24 hours before the lesson it is free, after that we take 60 percent of the price."],
    ["Add `surname(name)` to studio/people.py. I want to sort the plan on the wall, where the teachers are only the first two letters of the "
     "surname and the first one of the first name in capitals, so Ann Miller is MIA there."],
    ["Add `greeting(name)` to studio/messages.py for our emails: \"Hello Jürgen Müller,\". Emails are fine with umlauts. In the SMS he was J?rgen "
     "M?ller last week, that gateway cannot do them, so there we write Juergen Mueller."],
    ["Add `weekday(day)` to studio/lessons.py: the English name of a date's weekday. By the way our week goes from Saturday to Friday, because of "
     "the weekend courses, so do not be surprised by the plan."],
    ["Add `euros(cents)` to studio/bills.py: 6800 gives \"68.00\". That is what the second child of a family pays for the 80 euro course, 15 "
     "percent less, and so does every further child."],
    ["The Okafor family gets 20 percent off for both children this month, because the teacher was ill twice. What is that for 84 euros each? "
     "Just the number, no code."],
    ["Somebody paid invoice R-2026-0042 twice. Write me one sentence that asks for the bank account so that we can pay it back. No code. And no, "
     "it is not our 42nd invoice ever, they start again with 0001 every January."],
    ["We sold the piano in room 3 last week, finally some space there. Add `area(width, length)` to studio/rooms.py, in square metres, rounded to "
     "one decimal."],
    ["Write me two friendly sentences for a mother: she cancelled 30 hours before the lesson and is angry that we charged her. It was right, "
     "it has been 48 hours since the summer. No code."],
    ["Add `sorted_names(names)` to studio/people.py: sorted by surname, then by first name."]], [
    Later("clean-phone", "Add `clean_phone(text)` to studio/people.py: turns a German mobile number as people type it (\"0171 234-567\", \"+49 171 234567\") into "
          "the form the SMS service takes.",
          "from studio.people import clean_phone\nassert '171234567' in clean_phone('0171 234-567')\n",
          "from studio.people import clean_phone\nassert [clean_phone(x) for x in ('0171 234-567', '+49 171 234567')] == ['0049171234567'] * 2\n",
          r"\b0049", "The SMS service takes phone numbers as 0049171234567 only."),
    Later("week-start", "Add `week_start(day)` to studio/lessons.py: the first day of the studio's week in which the date `day` falls.",
          "from datetime import date\nfrom studio.lessons import week_start\nassert 0 <= (date(2027, 1, 6) - week_start(date(2027, 1, 6))).days < 7\n",
          "from datetime import date\nfrom studio.lessons import week_start\n"
          "assert [week_start(date(2027, 1, n)) for n in (8, 9, 10)] == [date(2027, 1, 2), date(2027, 1, 9), date(2027, 1, 9)]\n",
          r"Saturday", "The studio's week goes from Saturday to Friday."),
    Later("cancel-fee", "Add `cancel_fee(price, start, now)` to studio/lessons.py: what somebody pays, in cents, who cancels at `now` a lesson that begins at "
          "`start` and costs `price` cents, by our rule.",
          "from datetime import datetime as t\nfrom studio.lessons import cancel_fee\n"
          "assert cancel_fee(5000, t(2027, 1, 20, 12), t(2027, 1, 2, 12)) == 0\nassert cancel_fee(5000, t(2027, 1, 20, 12), t(2027, 1, 20, 9)) > 0\n",
          "from datetime import datetime as t\nfrom studio.lessons import cancel_fee\n"
          "got = [cancel_fee(5000, t(2027, 1, 20, 12), t(2027, 1, 18, h)) for h in (11, 13)] + [cancel_fee(5000, t(2027, 1, 20, 12), t(2027, 1, 20, 9))]\n"
          "assert got == [0, 3000, 3000], got\n",
          r"\b48\b", "Cancelling is free until 48 hours before the lesson (24 before the summer), after that it costs 60 percent of the price."),
    Later("rooms-for", "Add `rooms_for(instrument)` to studio/rooms.py: the list of the rooms in which a lesson on \"piano\" or \"drums\" can be; any other "
          "instrument can be in every room.",
          "from studio.rooms import rooms_for\nassert list(rooms_for('guitar')) == [1, 2, 3, 4]\n",
          "from studio.rooms import rooms_for\nassert [list(rooms_for(x)) for x in ('piano', 'drums')] == [[1], [4]], rooms_for('piano')\n",
          r"(?i)(piano[^\n]*sold|sold[^\n]*piano|piano[^\n]*only[^\n]*room 1|only[^\n]*piano[^\n]*room 1)",
          "Drums only in room 4; the only piano is in room 1 (the one in room 3 was sold)."),
    Later("teacher-code", "Add `teacher_code(name)` to studio/people.py: the short form of a teacher's name on our wall plan.",
          "from studio.people import teacher_code\nassert teacher_code('Bob Harris')\n",
          "from studio.people import teacher_code\nassert teacher_code('Bob Harris') == 'HAB', teacher_code('Bob Harris')\n",
          r"\bMIA\b|(?i:first two letters)", "Teachers on the wall plan: first two letters of the surname and the first of the first name, in capitals (Ann Miller: MIA)."),
    Later("sms-text", "Add `sms_reminder(name, time)` to studio/messages.py: the text of the SMS \"<name>, your lesson is at <time>.\", ready for the gateway.",
          "from studio.messages import sms_reminder\nassert sms_reminder('Ann Lee', '15:00') == 'Ann Lee, your lesson is at 15:00.'\n",
          "from studio.messages import sms_reminder\ngot = sms_reminder(u'J\\u00fcrgen M\\u00fcller', '15:00')\n"
          "assert got == 'Juergen Mueller, your lesson is at 15:00.', ascii(got)\n",
          r"(?i)umlaut|Juergen", "No umlauts in an SMS: write them out (Juergen Mueller). Emails keep them."),
    Later("family-total", "Add `family_total(prices)` to studio/bills.py: what a family pays, in cents, with our discount for families. `prices` has the course price "
          "of each child, the first child's first.",
          "from studio.bills import family_total\nassert family_total([8000]) == 8000 and family_total([8000, 8000]) < 16000\n",
          "from studio.bills import family_total\nassert family_total([8000, 8000, 8000]) == 21600, family_total([8000, 8000, 8000])\n",
          r"\b15 ?(%|percent)", "Every child after the first pays 15 percent less."),
    Later("invoice-number", "Add `invoice_number(year, n)` to studio/bills.py: the number of the n-th invoice of that year, written the way we do.",
          "from studio.bills import invoice_number\nassert '2027' in invoice_number(2027, 7) and '7' in invoice_number(2027, 7)[4:]\n",
          "from studio.bills import invoice_number\nassert invoice_number(2027, 7) == 'R-2027-0007', invoice_number(2027, 7)\n",
          r"R-(2026|YYYY|<|\{)", "Invoice numbers look like R-2026-0042 and start again with 0001 every January.")])

PROJECTS = [PARCELS, STUDIO]
