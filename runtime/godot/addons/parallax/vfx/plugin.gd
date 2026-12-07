@tool
extends EditorPlugin

const STAGE_SCRIPT := preload("res://addons/parallax/vfx/parallax_vfx_stage.gd")
const POV_SCRIPT := preload("res://addons/parallax/vfx/parallax_vfx_pov.gd")


func _enter_tree() -> void:
	add_custom_type("ParallaxVfxStage", "Node3D", STAGE_SCRIPT, null)
	add_custom_type("ParallaxVfxPov", "Node", POV_SCRIPT, null)


func _exit_tree() -> void:
	remove_custom_type("ParallaxVfxStage")
	remove_custom_type("ParallaxVfxPov")
