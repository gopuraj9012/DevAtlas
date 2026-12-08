using System;

namespace Trading.Shared
{
    public interface IQuoteService
    {
        decimal GetQuote(string symbol);
        Quote[] History(string symbol, int days);
    }

    [Serializable]
    public class Quote
    {
        public string Symbol { get; set; }
        public decimal Price { get; set; }
        public DateTime At { get; set; }
    }
}
