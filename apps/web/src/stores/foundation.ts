import { defineStore } from "pinia";
import { ref } from "vue";

export const useFoundationStore = defineStore("foundation", () => {
  const ready = ref(false);

  function markReady(): void {
    ready.value = true;
  }

  return { ready, markReady };
});
