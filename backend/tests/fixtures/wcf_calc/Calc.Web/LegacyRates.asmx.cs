using System;
using System.Collections.Generic;
using System.Web.Script.Services;
using System.Web.Services;

namespace Calc.Web
{
    [WebService(Namespace = "http://contoso.com/rates")]
    [WebServiceBinding(ConformsTo = WsiProfiles.BasicProfile1_1)]
    [ScriptService]
    public class LegacyRates : System.Web.Services.WebService
    {
        [WebMethod]
        public decimal GetRate(string currency)
        {
            if (string.IsNullOrEmpty(currency))
                throw new ArgumentException("currency is required");
            return currency == "EUR" ? 1.08m : 1m;
        }

        [WebMethod]
        public List<Order> RecentOrders(int count, DateTime since)
        {
            var list = new List<Order>();
            for (var i = 1; i <= count; i++)
                list.Add(new Order { Id = i, Customer = "C" + i, Total = i * 10.5m });
            return list;
        }

        public string NotAWebMethod() { return "x"; }
    }
}
