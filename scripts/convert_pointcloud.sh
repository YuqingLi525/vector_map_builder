#!/bin/bash
# ./convert_pointcloud.sh <input.pcd|input.las|input.laz> [output_name]
set -eu

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "用法: $0 <input.pcd|input.las|input.laz> [output_name]" >&2
    exit 2
fi

input=$(realpath -- "$1")
output_name=${2:-$(basename -- "${input%.*}")}
case "$output_name" in
    ""|.*|*/*|*\\*)
        echo "非法点云名称: $output_name" >&2
        exit 2
        ;;
esac

project_dir=$(cd -- "$(dirname -- "$0")/.." && pwd)
output_dir=${LANELET_POINTCLOUD_DIR:-"$project_dir/data/pointclouds"}
output_dir=$(realpath -m -- "$output_dir")
cd "$project_dir"
exec "${LANELET_PYTHON:-python}" -m backend.app.converters.potree -- "$input" "$output_dir/$output_name"
