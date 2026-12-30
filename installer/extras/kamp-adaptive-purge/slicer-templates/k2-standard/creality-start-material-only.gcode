; Creality K2 Standard 0.4 mm - Creality Print
M140 S0
M104 S0
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}"
T[initial_no_support_extruder]
M109 S[nozzle_temperature_initial_layer]
M204 S2000
_K2_STANDARD_FIXED_PURGE SLICER=CREALITY FEED={filament_max_volumetric_speed[initial_extruder]/0.3*60}
