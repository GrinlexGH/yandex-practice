"""Потоковый отбор топ-N предложений по цене из таблицы offers."""

__all__ = ["Offer", "iter_offers", "top_n_by_price"]

from price_arbiter.stream_top_offers import Offer, iter_offers, top_n_by_price
