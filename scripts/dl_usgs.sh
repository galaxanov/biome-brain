#!/bin/zsh
set -u
dest="/Volumes/Harrison/Claude Projects/arma-bigsur-map/gis/source_raw/usgs_1m"
base="https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_AZ_FEMA_R9_Lidar_2017_D18/TIFF"
proj="CA_AZ_FEMA_R9_Lidar_2017_D18"
log="$dest/_download.log"
tiles=(x59y404 x59y405 x60y401 x60y404 x60y405 x61y401 x61y402 x61y403 x61y404 x61y405 x62y400 x62y401 x62y402 x62y403 x62y404 x62y405)
echo "START $(date)" > "$log"
i=0
for t in $tiles; do
  i=$((i+1))
  f="USGS_1M_10_${t}_${proj}.tif"
  echo "[$i/${#tiles[@]}] $f" >> "$log"
  curl -fsS -C - -o "$dest/$f" "$base/$f" >> "$log" 2>&1 \
    && echo "  OK $(du -h "$dest/$f" | cut -f1)" >> "$log" \
    || echo "  FAIL $f" >> "$log"
done
echo "DONE $(date)" >> "$log"
