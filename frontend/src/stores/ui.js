// App-wide panels: the "new user" drawer and the delivery card can be opened from any page.
import { defineStore } from 'pinia'

export const useUi = defineStore('ui', {
  state: () => ({
    createOpen: false,
    delivery: null, // { id } or a full payload from the create call
    usersVersion: 0, // bumped whenever users change, lists reload
  }),
  actions: {
    openCreate() { this.createOpen = true },
    openDelivery(idOrPayload) {
      this.delivery = typeof idOrPayload === 'object' ? { payload: idOrPayload, id: idOrPayload.user.id } : { id: idOrPayload }
    },
    closeDelivery() { this.delivery = null },
    usersChanged() { this.usersVersion++ },
  },
})
