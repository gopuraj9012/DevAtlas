using System;
using Trading.Billing;
using Trading.Shared;

namespace Trading.Client
{
    internal static class Program
    {
        private static void Main()
        {
            var quotes = (IQuoteService)Activator.GetObject(typeof(IQuoteService), "tcp://localhost:8086/Quotes.rem");
            Console.WriteLine(quotes.GetQuote("MSFT"));
            new Ticker(quotes).Print("MSFT");
            var billing = new BillingComponent();
            billing.Charge(7, 12.5m);
        }
    }

    public class Ticker
    {
        private readonly IQuoteService _quotes;

        public Ticker(IQuoteService quotes)
        {
            _quotes = quotes;
        }

        public void Print(string symbol)
        {
            foreach (var q in _quotes.History(symbol, 5))
                Console.WriteLine(q.Price);
        }
    }
}
