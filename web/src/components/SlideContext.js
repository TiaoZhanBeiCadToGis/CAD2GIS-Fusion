import { createContext, useContext } from 'react'

export const DeckContext = createContext(null)
export const useSlideDeck = () => useContext(DeckContext)
