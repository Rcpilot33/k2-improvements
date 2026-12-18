; Creality K2 Standard 0.4 mm - Creality Print
M140 S0
M104 S0
; Creality Print bed type: {curr_bed_type}
{if curr_bed_type=="Epoxy Resin Plate"}
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}" SURFACE=epoxy
{elsif curr_bed_type=="High Temp Plate"}
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}" SURFACE=high_temp
{elsif curr_bed_type=="Textured PEI Plate"}
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}" SURFACE=textured_pei
{elsif curr_bed_type=="Customized Plate"}
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}" SURFACE=custom
{else}
; Unknown bed type: use the Textured PEI model as a safe fallback.
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single] MATERIAL="{filament_type[initial_tool]}" SURFACE=textured_pei
{endif}
T[initial_no_support_extruder]
M104 S[nozzle_temperature_initial_layer]
M204 S2000
G1 Z3 F600
M83
G1 Y150 F12000
G1 X0 F12000
G1 Z0.2 F600
G1 X0 Y150 F6000
G1 E0.8 F300
G1 X0 Y5 E9 F{filament_max_volumetric_speed[initial_extruder]/0.3*60}
G1 X150 Y5 E9 F{filament_max_volumetric_speed[initial_extruder]/0.3*60}
G92 E0
G1 Z1 F600
