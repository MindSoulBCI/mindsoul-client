let nextId = 0;
export const PageSelect = {
  props: { modelValue: String, label: String, disabled: Boolean, options: { type: Array, default: () => [] } },
  emits: ['update:modelValue'],
  data() { return { open: false, focused: 0, id: 'page-select-' + ++nextId }; },
  computed: { selected() { return this.options.find(o => o.value === this.modelValue)?.label || '请选择'; } },
  watch: { disabled(value) { if (value) this.open = false; } },
  mounted() { document.addEventListener('pointerdown', this.outside); },
  beforeUnmount() { document.removeEventListener('pointerdown', this.outside); },
  methods: {
    outside(e) { if (!this.$el.contains(e.target)) this.open = false; },
    toggle() { if (this.disabled) return; this.open = !this.open; this.focused = Math.max(0, this.options.findIndex(o => o.value === this.modelValue)); },
    choose(o) { if (o.disabled) return; this.$emit('update:modelValue', o.value); this.open = false; this.$refs.trigger.focus(); },
    key(e) {
      if (e.key === 'Tab') { this.open = false; return; }
      if (e.key === 'Escape') { this.open = false; e.preventDefault(); e.stopPropagation(); return; }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' '].includes(e.key)) return;
      e.preventDefault();
      if (!this.open) { this.toggle(); return; }
      if (e.key === 'Enter' || e.key === ' ') { this.choose(this.options[this.focused]); return; }
      const direction = e.key === 'ArrowUp' || e.key === 'End' ? -1 : 1;
      let index = e.key === 'Home' ? -1 : e.key === 'End' ? this.options.length : this.focused;
      for (let n = 0; n < this.options.length; n++) {
        index = (index + direction + this.options.length) % this.options.length;
        if (!this.options[index].disabled) { this.focused = index; break; }
      }
    },
  },
  template: `<div class="page-select" @keydown="key"><button ref="trigger" type="button" class="select-trigger" role="combobox" :aria-label="label" aria-haspopup="listbox" :aria-expanded="open" :aria-controls="id" :aria-activedescendant="open ? id + '-' + focused : undefined" :disabled="disabled" @click="toggle">{{ selected }}<span aria-hidden="true">⌄</span></button><div v-if="open" :id="id" class="select-options" role="listbox" :aria-label="label"><button v-for="(o,i) in options" :key="o.value" :id="id + '-' + i" type="button" role="option" :aria-selected="o.value === modelValue" :aria-disabled="o.disabled || undefined" :disabled="o.disabled" :class="{focused: focused === i}" @click="choose(o)">{{ o.label }}<span v-if="o.value === modelValue" aria-hidden="true">✓</span></button></div></div>`,
};
