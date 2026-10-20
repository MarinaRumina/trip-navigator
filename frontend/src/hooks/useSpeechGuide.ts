/**
 * Кастомный React-хук голосового рассказчика (Audio Storyteller) на базе `window.speechSynthesis`.
 * Позволяет слушать Markdown-гид локации вслух в машине (Play / Pause / Stop) с автоматической
 * очисткой разметки Markdown и выбором русскоязычного голоса.
 */
import { useCallback, useEffect, useState } from "react";
import { stripMarkdownForSpeech } from "../utils/navigationLinks";

export interface SpeechGuideControls {
  isPlaying: boolean;
  isPaused: boolean;
  playText: (markdown: string) => void;
  pauseSpeech: () => void;
  resumeSpeech: () => void;
  stopSpeech: () => void;
}

/**
 * Управляет синтезом речи браузера (`window.speechSynthesis`) для озвучивания гида по месту.
 *
 * @returns Состояние воспроизведения (`isPlaying`, `isPaused`) и методы управления плеером.
 */
export function useSpeechGuide(): SpeechGuideControls {
  const [isPlaying, setIsPlaying] = useState(false);
  const [isPaused, setIsPaused] = useState(false);

  const stopSpeech = useCallback(() => {
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }
    setIsPlaying(false);
    setIsPaused(false);
  }, []);

  const playText = useCallback((markdown: string) => {
    if (typeof window === "undefined" || !window.speechSynthesis) return;
    const clean = stripMarkdownForSpeech(markdown);
    if (!clean) return;

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(clean);
    utterance.lang = "ru-RU";
    utterance.rate = 1.0;

    const voices = window.speechSynthesis.getVoices?.() || [];
    const ruVoice = voices.find((v) => v.lang?.toLowerCase().startsWith("ru"));
    if (ruVoice) {
      utterance.voice = ruVoice;
    }

    utterance.onend = () => {
      setIsPlaying(false);
      setIsPaused(false);
    };
    utterance.onerror = () => {
      setIsPlaying(false);
      setIsPaused(false);
    };

    window.speechSynthesis.speak(utterance);
    setIsPlaying(true);
    setIsPaused(false);
  }, []);

  const pauseSpeech = useCallback(() => {
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.pause();
      setIsPaused(true);
    }
  }, []);

  const resumeSpeech = useCallback(() => {
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.resume();
      setIsPaused(false);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (typeof window !== "undefined" && window.speechSynthesis) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  return {
    isPlaying,
    isPaused,
    playText,
    pauseSpeech,
    resumeSpeech,
    stopSpeech,
  };
}
