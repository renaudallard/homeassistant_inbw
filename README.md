<p align="center">
  <a href="https://github.com/renaudallard/homeassistant_inbw/releases/latest">
    <img src="https://img.shields.io/github/v/release/renaudallard/homeassistant_inbw?label=version&style=flat-square&sort=semver" alt="Latest release"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_inbw/actions/workflows/checks.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/renaudallard/homeassistant_inbw/checks.yml?style=flat-square&label=tests" alt="Tests"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_inbw/actions/workflows/hassfest.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/renaudallard/homeassistant_inbw/hassfest.yml?style=flat-square&label=hassfest" alt="hassfest"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_inbw/actions/workflows/hacs.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/renaudallard/homeassistant_inbw/hacs.yml?style=flat-square&label=hacs" alt="HACS validation"/>
  </a>
  <a href="https://www.home-assistant.io/">
    <img src="https://img.shields.io/badge/Home%20Assistant-2026.8%2B-41BDF5?logo=home-assistant&logoColor=white&style=flat-square" alt="Home Assistant"/>
  </a>
  <a href="https://hacs.xyz">
    <img src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=flat-square" alt="HACS custom repository"/>
  </a>
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/renaudallard/homeassistant_inbw?style=flat-square" alt="License"/>
  </a>
</p>

---

Reads your water bills and advances from the inBW customer portal,
[mon-eau.inbw.be](https://mon-eau.inbw.be), and checks each yearly bill
against the [Belgian water prices](https://github.com/renaudallard/homeassistant_be_water_prices)
integration.

inBW (ex IECBW) distributes water in 27 communes of Brabant wallon. Its
yearly bill settles a year of water against the advances paid during it.
This integration reads that bill line by line, holds every line against the
published tariff, and works out the advance that would make the next yearly
bill come out near 0.

Requires Home Assistant **2026.8** or newer.

## Installation

### Home Assistant Marketplace or HACS

Search for **inBW water** under *Settings > Marketplace* (Home Assistant
2026.11 and later), or in HACS on an older version, install it and restart
Home Assistant. If it is not listed yet, add this repository as a custom
repository of type *Integration* first.

### Manually

Copy `custom_components/inbw_water` from a checkout into the
`custom_components` directory of your Home Assistant `config`, so that
`config/custom_components/inbw_water/manifest.json` exists, and restart. The
`inbw_water.zip` on a release holds those same files at its root, so unpack
it into a `custom_components/inbw_water` you make yourself.

## Setup

*Settings > Devices & services > Add integration > inBW water*, then the
email address and password of your inBW customer account. Every water
connection the account lists gets a device, named after its meter.

*Configure* on the entry then sets, per connection, two optional things:

- **Water meter sensor.** A sensor showing the meter's index, as the meter
  reads it, with the water device class. It gives the index the button sends
  when inBW asks for a reading, and makes the advance estimate follow your
  use.
- **be_water_prices entry.** An entry of the
  [Belgian water prices](https://github.com/renaudallard/homeassistant_be_water_prices)
  integration for inBW, to check the yearly bill against. A connection not
  configured yet uses the inBW entry when there is exactly one. Leave the
  field empty to check no bill.

The entry is titled with a masked form of your email address, such as
`s•••@e•••.com`, because Home Assistant writes entry titles into its own log
lines. *Reconfigure* changes the login, which has to reach the same
connections; a password the portal stops
accepting raises a reauthentication prompt, and the refused password is not
sent again until the entry is set up again, so failures cannot add up to a
locked account. Any sign in the portal answers with its sign in form again
counts as refused, whatever the form says; one it answers with anything else
but your account, as when it throttles, or whose answer is lost, is not
tried again for a quarter of an hour, and says the sign in did not complete.

## Entities

Each connection has:

| Entity | Purpose |
| --- | --- |
| `sensor.*_last_yearly_bill` | What the last yearly bill's period cost, VAT included, in EUR |
| `sensor.*_bill_difference` | The bill less what be_water_prices prices it at, VAT included, in EUR |
| `binary_sensor.*_bill_disagrees` | Problem when the bill disagrees with be_water_prices, OK when it agrees |
| `sensor.*_current_advance` | The advance inBW bills now, VAT included, in EUR |
| `sensor.*_advance_needed` | The advance that would bring the next yearly bill near 0, in EUR |
| `binary_sensor.*_reading_requested` | On while inBW asks for a meter reading |
| `button.*_submit_reading` | Send the meter sensor's index, only while a reading is asked for |

The portal is read every six hours. A refresh asked for within a quarter of
an hour of the last one shows what was read then.

## The last yearly bill

The newest yearly bill ("Facture annuelle") is downloaded once and read
line by line; the regular reads only list the invoices again. What was read
is kept across restarts, so a day the portal is down still shows the last
bill, with the reason in `last_error`. The advance invoices ("Facture
intermédiaire") hold no reading and are not read.

A bill is taken whole or not at all. Every line has to be its quantity times
its unit price, with its VAT; every block has to add up to the subtotal
printed under it, the blocks to the cost of the period with and without VAT,
each tier block to the volume billed, and the VAT table to the total; the
readings have to give that volume and the days between them, each pair its
own. A bill that does not, or that holds a row this does not know,
is refused rather than shown with figures that may be wrong, and is not
fetched again until the integration is updated: the sensor shows the bill
before it, and `last_error` names the one refused.

The state is the cost of the period with VAT, as the bill prints it. It is
not what was left to pay: that is `balance`, the bill's total after the
advances (`advances`) are taken off, negative for a refund. The attributes
also give `issued`, `period_start` and `period_end` (the days of the two
readings), `days`, `volume` in m³, `next_reading_month`, the `readings` and
every billed `lines`:

```yaml
- section: distribution   # distribution (CVD), sanitation (CVA) or other
  kind: distribution_tier2
  label: CVD - tranche 2 au tarif du 01.02.2025
  tariff: "2025-02-01"     # the day the line's tariff took effect
  start: null              # the days a yearly fee line covers
  end: null
  quantity: 144.0
  unit: m³                 # m³ or day
  unit_price: 2.6          # EUR, before VAT
  total: 374.4             # EUR, before VAT
  vat: 0.06
  total_incl: 396.864
```

The `lines` and `readings` are not written to the history.

## Checking the bill

With a be_water_prices entry set, or found as the only one for inBW, each
new bill is priced by that entry's `bill_cost` action: what the bill's
volume costs over the bill's days, card by card. That action came with
be_water_prices 2026.11.3.

- **Line by line.** Each line's unit price is held against the rate the
  Walloon rules give it on a card in force during the bill: half the CVD for
  the first tier, the CVD above it, 90 % of it past 5000 m³, the CVA past the
  first tier and nothing in it, the social fund, and 20 x CVD and 30 x CVA
  over 365 days for the yearly fees. A fee line is held to the card in force
  on its first day. Any other line is held to the cards of the days its
  tariff covers: from the day the line says it took effect, or the bill's
  first, to the day before the next tariff of the same block. A line whose
  days be_water_prices has no card of its own for, only one standing in, is
  listed in `unchecked_lines` rather than judged.
- **The total.** `sensor.*_bill_difference` is the bill less the volume as
  be_water_prices bills it plus the bill's own yearly fees on their cards.
  The fees come from the bill's lines because inBW bills them a year ahead,
  from the first of the month of the last reading for a year, 366 days when
  that year holds a 29 February, whatever days the readings cover. `expected` is the figure
  held against, and `months_on_stand_in_card` the months priced on a card
  that was not theirs, as be_water_prices holds no card of them.

`binary_sensor.*_bill_disagrees` is on when the lines off, each weighed by
its gap in unit price times its quantity with VAT, or the difference, come
to more than 5 EUR or 1 % of the bill, whichever is more. Its attributes give
`lines_off` (each with the `eur` it moves), `lines_off_eur`, `difference`
and `threshold`. Both show nothing, with the reason in `last_error`, while
there is no entry to use, or the one used is not loaded, not for inBW, or
too old to price a bill.

be_water_prices bills the first tier pro rata of each card's days, as the rules
on the bill say. inBW rounds it to whole m³ and, when a tariff changes during
the period, fills it with the volume of the older tariff first. On a bill
that spans a tariff change the two can then differ by several euros, close
to the 5 EUR or 1 % the bill has to be off by to disagree; the lines are
still each held to their own tariff.

## The advance needed

inBW bills a fixed advance, every quarter or two months, and settles the
year with the yearly bill. The advance it sets is the year's cost shared
over the advances and the yearly bill, which it counts as one more payment:
that bill then asks for about one more advance. `sensor.*_advance_needed`
gives instead what each advance left should be for the next yearly bill to
come out near 0:

- **The period** runs from the last reading to the next one, in the month
  the last bill names, on the day of the month of the last reading.
- **The volume** is what the meter sensor shows above the last index billed,
  when one is set and reads plausibly, plus the last period's daily volume
  over the days left; without one, the last period's daily volume over the
  whole period.
- **The price** is the card the be_water_prices entry prices yesterday on,
  when there is one, so the card in force now, else the newest rates the last
  bill printed, with a year of fees, as the next yearly bill will bill ahead.

The state is what that bill costs less the advances invoiced since the last
one, shared over the advances left. Its attributes give the `expected_bill`,
`expected_regularisation` (what the yearly bill will ask if the advance stays
as it is), `even_share` (what is left shared over the advances and the
yearly bill, as inBW sets it), `volume`, `volume_so_far`, `period_start`,
`period_end` and `rates_from`. With no advance left before the reading it
shows nothing.

## Sending a meter reading

inBW asks for a reading once a year, around the reading month; the page of
the form says so itself, and `binary_sensor.*_reading_requested` follows it.
At any other time the portal takes the same form as a request to change the
advances, and says a reading sent then is not used. So
`button.*_submit_reading` sends the meter sensor's index, in whole m³ as the
black digits of the meter, dated today, only while a reading is asked for;
otherwise the press fails with the reason and nothing is sent. It is never
sent by itself. A reading below the last index billed is refused before it
is sent, and once a yearly bill gives the pace, so is one far above what it
allows, such as litres shown without their unit.

The form has not been seen yet while inBW asks for a reading, so no reading
has been sent this way so far. After pressing, check on mon-eau.inbw.be that
the reading arrived, and open an issue if it did not.

## Diagnostics and privacy

*Download diagnostics* on the entry shows, per connection, what was read and
why the rest was not. Your email address, password, meter, connection and
bill numbers are left out. The bills are fetched from mon-eau.inbw.be with
the login's own session, read inside Home Assistant and sent nowhere else.

## Limitations

- Only bills in French have been seen; inBW bills in French.
- The bill check reads the Walloon rules only, which are the ones inBW bills.
- Sending a reading is untested during a real request, see
  [Sending a meter reading](#sending-a-meter-reading).
- The layout read is the one of inBW's yearly bills from 2023 to 2026. A new
  layout is refused, with the row it does not know in `last_error`; please
  open an issue with it.

## Development

```sh
pip install -r requirements-dev.txt
ruff format --check custom_components tests tools
ruff check custom_components tests tools
mypy custom_components/inbw_water tests tools
python tools/check-translations.py
pytest tests
```

The tests build bills laid out as inBW's are, with made up references; no
real bill is kept in the repository.

The images in `custom_components/inbw_water/brand` are inBW's own logo and
app icon, as mon-eau.inbw.be serves them, trimmed; HACS validates them and
Home Assistant shows them for the integration.

## License

BSD 2-Clause, see [LICENSE](./LICENSE).
