# Sample data

Small public datasets for trying MapComposer (the test site's **Try a sample** button uses them).
They are for testing only, not for official maps.

| Folder | What | Source and licence |
|---|---|---|
| `northeast_states` | The eight North East states, with an `area_km2` field for graduated colours | [Natural Earth](https://www.naturalearthdata.com/) 1:10m admin-1, public domain |
| `nagaland_network` | Nagaland boundary, main roads, a river, Kohima town | Natural Earth 1:10m roads, rivers, populated places, public domain |
| `kohima_terrain` | 90 m elevation around Kohima (about 33 x 28 km) | Copernicus DEM GLO-90, see below |

Natural Earth layers were downloaded from the official Natural Earth GitHub repository (`nvkelso/natural-earth-vector`)
and clipped to Nagaland / North East India. Natural Earth is coarse: roads and rivers are only the biggest ones.

**Copernicus DEM notice** (required by its licence): produced using Copernicus WorldDEM-90
© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union
and ESA; all rights reserved. The organisations in charge of the Copernicus programme by law or by delegation do
not incur any liability for any use of the Copernicus WorldDEM-90. The tile was read from the
[Copernicus DEM open data registry on AWS](https://registry.opendata.aws/copernicus-dem/) and cut to the Kohima area.
