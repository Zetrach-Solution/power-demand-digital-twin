{# A Japanese text a model writes, as code points, so this file stays in English (the language rule keeps Japanese to data values and source identifiers);
   the meaning of each is the key.
   pv_mesh_1km_method is the method text each row of public_data.pv_mesh_1km has carried since its retired builder wrote it, kept so that the readers'
   columns stay the same (models/pv_mesh_1km.sql): "dasymetric: FIT certified capacity (below 10 kW, currently valid) x detached-household share
   (detached-house allocation, household fallback)". #}
{% macro fit_label(name) %}
{%- set labels = {
  'pv_mesh_1km_method': "('dasymetric: FIT' || chr(35469) || chr(23450) || chr(23481) || chr(37327) || '(10kW' || chr(26410) || chr(28288) || chr(12539) || chr(29694) || chr(26377) || chr(21177) || ')' || chr(215) || chr(19968) || chr(25144) || chr(24314) || chr(19990) || chr(24111) || chr(12471) || chr(12455) || chr(12450) || '(' || chr(25144) || chr(24314) || chr(25353) || chr(20998) || chr(12539) || chr(19990) || chr(24111) || chr(12501) || chr(12457) || chr(12540) || chr(12523) || chr(12496) || chr(12483) || chr(12463) || ')')"
} -%}
{{ labels[name] }}
{%- endmacro %}
