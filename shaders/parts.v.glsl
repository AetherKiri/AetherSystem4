/* Copyright (C) 2019 Nunuhara Cabbage <nunuhara@haniwa.technology>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://gnu.org/licenses/>.
 */

// 24 instances * at most 8 vectors + 8 shared vectors fits the GLES 3
// minimum of 256 vertex uniform vectors. Single draws use instance zero.
const int BATCH_SIZE = 24;
uniform mat4 world_transform[BATCH_SIZE];
uniform mat4 view_transform;
uniform mat4 inv_clipper_transform;
uniform vec4 uv_rect[BATCH_SIZE];
uniform float blend_rate[BATCH_SIZE];
uniform vec3 add_color[BATCH_SIZE];
uniform vec3 multiply_color[BATCH_SIZE];

in vec4 vertex_pos;
in vec2 vertex_uv;
out vec2 tex_coord;
out vec2 clip_coord;
flat out float instance_alpha;
flat out vec3 instance_add;
flat out vec3 instance_multiply;

void main() {
	vec4 world_pos = world_transform[gl_InstanceID] * vertex_pos;
	gl_Position = view_transform * world_pos;
	vec4 uv = uv_rect[gl_InstanceID];
	tex_coord = uv.xy + vertex_uv * uv.zw;
	instance_alpha = blend_rate[gl_InstanceID];
	instance_add = add_color[gl_InstanceID];
	instance_multiply = multiply_color[gl_InstanceID];
	clip_coord = (inv_clipper_transform * world_pos).xy;
}
