<template>
  <div class="insight-loader" role="status" aria-live="polite" :style="{ height }">
    <div class="insight-loader__spectrum" aria-hidden="true">
      <span
        v-for="(peak, i) in peaks"
        :key="i"
        class="insight-loader__peak"
        :style="{ '--peak': peak, animationDelay: `${i * 90}ms` }"
      ></span>
    </div>
    <div class="insight-loader__label">{{ label }}</div>
  </div>
</template>

<script lang="ts">
import { defineComponent } from 'vue'

/**
 * What a view shows while it waits for its arguments or its code: a few
 * spectrum peaks rising and falling. It draws in the app's primary colour once
 * the theme is known (--insight-primary) and in a grey that reads on light and
 * dark pages before that, since the first render brings the theme.
 */
export default defineComponent({
  name: 'InsightLoader',
  props: {
    label: { type: String, default: 'Loading' },
    height: { type: String, default: '200px' },
  },
  setup() {
    // Relative peak heights, like a small isotope pattern next to a few fragments
    return { peaks: [0.35, 0.7, 0.45, 1, 0.6, 0.3, 0.8, 0.4, 0.55] }
  },
})
</script>

<style>
.insight-loader {
  --insight-loader-color: var(--insight-primary, #8c93a3);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  width: 100%;
  box-sizing: border-box;
  animation: insight-loader-in 240ms ease-out both;
  /* Short waits show nothing: the loader fades in only after a moment */
  animation-delay: 120ms;
}

.insight-loader__spectrum {
  display: flex;
  align-items: flex-end;
  gap: 6px;
  height: 56px;
  padding: 0 6px;
  border-bottom: 1.5px solid color-mix(in srgb, var(--insight-loader-color) 45%, transparent);
}

.insight-loader__peak {
  width: 5px;
  height: calc(var(--peak) * 100%);
  border-radius: 2px 2px 0 0;
  background: linear-gradient(
    to top,
    color-mix(in srgb, var(--insight-loader-color) 55%, transparent),
    var(--insight-loader-color)
  );
  transform-origin: bottom;
  animation: insight-loader-peak 1.2s ease-in-out infinite;
}

.insight-loader__label {
  font-size: 0.85rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: rgba(128, 128, 128, 0.9);
}

.insight-loader__label::after {
  content: '';
  display: inline-block;
  width: 1.2em;
  text-align: left;
  animation: insight-loader-dots 1.2s steps(4, end) infinite;
}

@keyframes insight-loader-peak {
  0%,
  100% {
    transform: scaleY(0.15);
    opacity: 0.45;
  }
  50% {
    transform: scaleY(1);
    opacity: 1;
  }
}

@keyframes insight-loader-dots {
  0% { content: ''; }
  25% { content: '.'; }
  50% { content: '..'; }
  75% { content: '...'; }
}

@keyframes insight-loader-in {
  from { opacity: 0; }
  to { opacity: 1; }
}

@media (prefers-reduced-motion: reduce) {
  .insight-loader__peak {
    animation: none;
    transform: none;
  }
  .insight-loader__label::after {
    animation: none;
    content: '...';
  }
}
</style>
