using System;
using System.Collections.Generic;
using Trading.Shared;

namespace Trading.Server
{
    public class QuoteService : MarshalByRefObject, IQuoteService
    {
        public decimal GetQuote(string symbol)
        {
            return symbol == "MSFT" ? 420.5m : 10m;
        }

        public Quote[] History(string symbol, int days)
        {
            var list = new List<Quote>();
            for (var i = 0; i < days; i++)
                list.Add(new Quote { Symbol = symbol, Price = GetQuote(symbol), At = DateTime.UtcNow.AddDays(-i) });
            return list.ToArray();
        }

        public override object InitializeLifetimeService()
        {
            return null;
        }
    }
}
