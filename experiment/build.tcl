# build.tcl
#
# Builds experiment_top (the UART-controlled experiment) for the Nexys 4 DDR
# and copies the bitstream to bitstream/experiment_top.bit.
#
# From the repo root:
#   vivado -mode batch -source experiment/build.tcl
# or, in a Vivado Tcl console with no project open:
#   source {<path to repo>/experiment/build.tcl}
#
# The project is created fresh in experiment/build/ (ignored by git) on every
# run, so it never touches vivavado/vivavado.xpr, the switch demo's project.

set script_dir [file dirname [file normalize [info script]]]
set repo       [file dirname $script_dir]
set build_dir  [file join $script_dir build]

create_project -force sng_experiment $build_dir -part xc7a100tcsg324-1

set sources {
    sv_code/experiment_top.sv
    sv_code/uart.sv
    sv_code/sng_experiment.sv
    sv_code/sng_controller.sv
    sv_code/sng.sv
    sv_code/sng_lut.sv
    sv_code/lfsr_shuffle.sv
    sv_code/sng_comparator.sv
}
foreach src $sources {
    add_files -norecurse [file join $repo $src]
}

# The LUTs are read with $readmemh by bare file name, so they must be design
# sources of type Memory Initialization Files.
foreach lut {lut_a.mem lut_b.mem lut_s.mem} {
    set path [file join $repo Python_Code $lut]
    if {![file exists $path]} {error "Missing $path"}
    add_files -norecurse $path
    set_property file_type {Memory Initialization Files} [get_files $path]
}

add_files -fileset constrs_1 -norecurse [file join $repo constraints experiment.xdc]
set_property top experiment_top [current_fileset]
update_compile_order -fileset sources_1

launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1

set impl_dir  [get_property DIRECTORY [get_runs impl_1]]
set bitstream [file join $impl_dir experiment_top.bit]
if {![file exists $bitstream]} {
    error "Bitstream generation failed. See the synth_1 and impl_1 logs in $build_dir."
}

set wns [get_property STATS.WNS [get_runs impl_1]]
puts "Worst negative slack: $wns ns"
if {$wns < 0} {puts "WARNING: timing not met at 100 MHz."}

file mkdir [file join $repo bitstream]
file copy -force $bitstream [file join $repo bitstream experiment_top.bit]
puts "PROGRAM THIS FILE: [file join $repo bitstream experiment_top.bit]"
