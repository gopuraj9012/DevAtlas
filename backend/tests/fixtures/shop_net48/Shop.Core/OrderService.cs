using System.Configuration;

namespace Shop.Core
{
    public class OrderService : IOrderService
    {
        public Order Find(int id)
        {
            var currency = ConfigurationManager.AppSettings["Currency"];
            return id <= 0 ? null : new Order { Id = id, Customer = "Contoso " + currency, Total = 10m * id };
        }
    }
}
