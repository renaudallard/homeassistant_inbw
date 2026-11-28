# Copyright (c) 2026 Renaud Allard <renaud@allard.it>
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

"""Constants of the inBW water integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "inbw_water"

BASE_URL: Final = "https://mon-eau.inbw.be"
HOST: Final = "mon-eau.inbw.be"

# Per connection options, under CONF_CONNECTIONS keyed by the portal's id.
CONF_CONNECTIONS: Final = "connections"
CONF_METER: Final = "meter"
CONF_PRICE_ENTRY: Final = "price_entry"

# The integration that prices a bill, and the action it does it with.
PRICE_DOMAIN: Final = "be_water_prices"
PRICE_SERVICE: Final = "bill_cost"
PRICE_UTILITY: Final = "inbw"

# The portal is read this often. Bills come once a year and advances once a
# quarter, but a reading request is open for a few weeks only.
UPDATE_INTERVAL: Final = timedelta(hours=6)
# A refresh asked for sooner than this after the last one, by
# homeassistant.update_entity for instance, gets what was read then.
MIN_FETCH_INTERVAL: Final = timedelta(minutes=15)

# Bill check thresholds, as in the eneco integration: the bill disagrees
# when the lines off, or the difference, move it by more than the larger.
DISAGREE_EUR: Final = 5.0
DISAGREE_SHARE: Final = 0.01

STORE_VERSION: Final = 1
