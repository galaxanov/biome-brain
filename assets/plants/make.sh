#!/bin/sh
# Everything, from nothing: make.sh <blender.exe> <python.exe> <work folder>. About 5 minutes.
# <work folder> also needs bark_tilia_cordata.png and bark_carpinus_betulus.png for --look (own renders only).
set -e
here=$(cd "$(dirname "$0")" && pwd); b="$1"; p="$2"; w="$3"; out="$here/../../enfusion/models/Assets/Vegetation/BiomeBrain"
blend() { "$b" -b --factory-startup -P "$@"; }
pack() { "$p" "$here/pack.py" "$w" "$1" "$out/$2"; }
blend "$here/sheets.py" -- "$w"
pack redwood Redwood_01/Data/BB_Redwood_Spray_01
pack fern SwordFern_01/Data/BB_SwordFern_Frond_01
pack alder Alder_01/Data/BB_Alder_Leaf_01
blend "$here/plants.py" -- "$w" --bake --fbx
pack redwood_far Redwood_01/Data/BB_Redwood_Far_01
pack alder_far Alder_01/Data/BB_Alder_Far_01
"$p" "$here/write_resources.py"
# the opacity with its small levels is ours, not Workbench's (opacity.py says why); it needs the .edds of an earlier import
add="$here/../../enfusion/addon/Assets/Vegetation/BiomeBrain"
solid() { "$p" "$here/opacity.py" "$out/$1_A.tif" "$add/$1_A.edds" $2; }
solid Redwood_01/Data/BB_Redwood_Spray_01 "$w/redwood_cells.json"
solid Alder_01/Data/BB_Alder_Leaf_01 "$w/alder_cells.json"
solid Redwood_01/Data/BB_Redwood_Far_01
solid Alder_01/Data/BB_Alder_Far_01
