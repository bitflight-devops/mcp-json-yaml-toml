#!/bin/sh
# What a person reads for each of these files. output.txt has the answers of the first run
cd "$(dirname "$0")/.."
c="./jyt-core check"; show="python3 demo/show.py"; gone="https://schemas.example/team.json=HTTP 404"
echo "# wrong values";            $show server.json $c demo/server.json --schema demo/server.schema.json
echo "# a link, first call";      $show o1.json $c demo/o1.json --schema demo/open.schema.json
echo "# a link that Python could not fetch"; $show o1.json $c demo/o1.json --schema demo/open.schema.json --without "$gone"
echo "# draft 3";                 $show three.json $c demo/three.json --schema demo/draft3.schema.json
echo "# forms in forms, 40 levels"; $show f40.json $c ../data/nested-forms/f40.json --schema ../data/nested-forms/forms.json
